import * as oidc from 'openid-client';
import { z } from 'zod';
import { DesktopError } from './errors.js';
import type { Credentials } from './secure-store.js';
import { DYNAMIC_CLIENT } from './callback.js';

export const ISSUER = 'https://auth.openai.com';
export const RESOURCE = 'https://api.openai.com/v1';
export const SCOPES = 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct';
export const PLAN_SCOPE = 'chatgpt.tokens.use.direct';
export const USAGE_URL = 'https://chatgpt.com/settings/usage';
type TokenSet = oidc.TokenEndpointResponse & oidc.TokenEndpointResponseHelpers;
const catalogSchema = z.object({ models: z.array(z.object({
  slug: z.string().min(1).max(256), display_name: z.string().min(1).max(256), visibility: z.string(),
})).max(1000) });

export class Provider {
  private metadata?: Promise<oidc.ServerMetadata>;
  constructor(private readonly request: typeof fetch = fetch) {}

  private transport(signal?: AbortSignal): oidc.CustomFetch {
    return (url, options) => {
      signal?.throwIfAborted();
      const signals = [signal, options.signal].filter((s): s is AbortSignal => !!s);
      const body = options.body instanceof Uint8Array ? new Uint8Array(options.body) : options.body;
      return this.request(url, { ...options, body, redirect: 'error',
        ...(signals.length ? { signal: AbortSignal.any(signals) } : {}) });
    };
  }

  private async configuration(clientId: string, signal?: AbortSignal): Promise<oidc.Configuration> {
    this.metadata ??= oidc.discovery(new URL(ISSUER), DYNAMIC_CLIENT, undefined, oidc.None(), {
      timeout: 15, [oidc.customFetch]: this.transport(signal),
    }).then(config => {
      const metadata = config.serverMetadata();
      for (const endpoint of [metadata.authorization_endpoint, metadata.token_endpoint, metadata.jwks_uri, metadata.revocation_endpoint]) {
        if (!endpoint || new URL(endpoint).origin !== ISSUER) throw new Error('Unexpected OpenAI identity endpoint');
      }
      return metadata;
    }).catch(error => { this.metadata = undefined; throw error; });
    const config = new oidc.Configuration(await this.metadata, clientId, undefined, oidc.None());
    config.timeout = 20;
    config[oidc.customFetch] = this.transport(signal);
    oidc.enableNonRepudiationChecks(config);
    return config;
  }

  async authorization(input: { clientId?: string; hostId: string; redirectUri: string;
    state: string; nonce: string; verifier: string; idTokenHint?: string; signal: AbortSignal }): Promise<URL> {
    const config = await this.configuration(input.clientId || DYNAMIC_CLIENT, input.signal);
    return oidc.buildAuthorizationUrl(config, {
      response_type: 'code', redirect_uri: input.redirectUri, scope: SCOPES, resource: RESOURCE,
      state: input.state, nonce: input.nonce, ext_agent_host_id: input.hostId,
      code_challenge: await oidc.calculatePKCECodeChallenge(input.verifier), code_challenge_method: 'S256',
      ...(!input.clientId ? { agent_name_hint: 'NFLDB' } : {}),
      ...(input.idTokenHint ? { id_token_hint: input.idTokenHint } : {}),
    });
  }

  async exchange(input: { clientId: string; callback: URL; state: string; nonce: string;
    verifier: string; signal: AbortSignal }) {
    const config = await this.configuration(input.clientId, input.signal);
    const tokens = await oidc.authorizationCodeGrant(config, input.callback, {
      expectedState: input.state, expectedNonce: input.nonce,
      pkceCodeVerifier: input.verifier, idTokenExpected: true,
    }, { resource: RESOURCE });
    const claims = tokens.claims();
    if (!claims?.sub || !tokens.id_token) throw new Error('No verified identity');
    return { credentials: credentials(tokens), subject: claims.sub,
      ...(typeof claims.email === 'string' ? { email: claims.email } : {}),
      ...(typeof claims.name === 'string' ? { name: claims.name } : {}) };
  }

  async refresh(clientId: string, previous: Credentials, subject: string, signal?: AbortSignal): Promise<Credentials> {
    if (!previous.refreshToken) throw new DesktopError('sign_in_required', 'Sign in again to continue.');
    const config = await this.configuration(clientId, signal);
    const tokens = await oidc.refreshTokenGrant(config, previous.refreshToken, { resource: RESOURCE });
    const claims = tokens.claims();
    if (claims && claims.sub !== subject) throw new Error('Refreshed identity changed');
    return credentials(tokens, previous);
  }

  async revoke(clientId: string, refreshToken: string): Promise<void> {
    await oidc.tokenRevocation(await this.configuration(clientId), refreshToken, { token_type_hint: 'refresh_token' });
  }

  async models(token: string, signal: AbortSignal) {
    const response = await this.request(`${RESOURCE}/models`, {
      headers: { Authorization: `Bearer ${token}` }, redirect: 'error',
      signal: AbortSignal.any([signal, AbortSignal.timeout(20_000)]),
    });
    if (!response.ok) throw new DesktopError('catalog_unavailable', 'The model list could not be loaded. Try again or reconnect your account.');
    return catalogSchema.parse(await response.json()).models.filter(model => model.visibility === 'list')
      .map(model => ({ slug: model.slug, displayName: model.display_name }));
  }
}

function credentials(tokens: TokenSet, previous?: Credentials): Credentials {
  const idToken = tokens.id_token || previous?.idToken;
  if (!idToken || !tokens.expires_in || !Number.isFinite(tokens.expires_in) || tokens.expires_in <= 0) {
    throw new Error('Incomplete token response');
  }
  return {
    accessToken: tokens.access_token, idToken,
    ...(tokens.refresh_token || previous?.refreshToken ? { refreshToken: tokens.refresh_token || previous?.refreshToken } : {}),
    expiresAt: Date.now() + tokens.expires_in * 1000,
    // Refresh without scope retains the previous grant. A narrower returned grant is authoritative.
    scopes: tokens.scope === undefined ? previous?.scopes || [] : tokens.scope.split(/\s+/).filter(Boolean),
  };
}
