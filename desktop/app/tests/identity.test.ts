import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { test, type TestContext } from 'node:test';
import { generateKeyPair, exportJWK, SignJWT } from 'jose';
import { Accounts } from '../src/accounts.js';
import { Provider, ISSUER, SCOPES } from '../src/provider.js';
import { storeForTest } from './helpers.js';

type Fault = 'nonce' | 'audience' | 'issuer' | 'expired' | 'signature' | 'subject' | 'scope' | 'exchange';
async function setup(t: TestContext, fault?: Fault) {
  const storage = await storeForTest(t);
  const pair = await generateKeyPair('RS256'), wrong = await generateKeyPair('RS256');
  const jwk = { ...await exportJWK(pair.publicKey), kid: 'fixture-key', use: 'sig', alg: 'RS256' };
  let authorization: URL;
  let refreshes = 0, revocations = 0;
  let refreshScope: string | undefined, revokeFails = false;
  let refreshBlock: Promise<void> | undefined;
  let refreshStarted: (() => void) | undefined;
  let revokedToken: string | null = null;
  const metadata = { issuer: ISSUER, authorization_endpoint: `${ISSUER}/api/accounts/authorize`,
    token_endpoint: `${ISSUER}/api/accounts/oauth/token`, jwks_uri: `${ISSUER}/.well-known/jwks.json`,
    revocation_endpoint: `${ISSUER}/api/accounts/oauth/revoke`, response_types_supported: ['code'],
    id_token_signing_alg_values_supported: ['RS256'], token_endpoint_auth_methods_supported: ['none'] };
  const request: typeof fetch = async (input, options) => {
    const url = String(input);
    if (url.endsWith('/.well-known/openid-configuration')) return Response.json(metadata);
    if (url.endsWith('/.well-known/jwks.json')) return Response.json({ keys: [jwk] });
    if (url.endsWith('/oauth/revoke')) {
      revocations++;
      revokedToken = new URLSearchParams(String(options?.body)).get('token');
      assert.equal(new URLSearchParams(String(options?.body)).get('client_id'), 'fixture-issued');
      return new Response(null, { status: revokeFails ? 503 : 200 });
    }
    assert.equal(url, metadata.token_endpoint);
    const parameters = new URLSearchParams(String(options?.body));
    assert.equal(parameters.get('client_id'), 'fixture-issued');
    assert.equal(parameters.get('resource'), 'https://api.openai.com/v1');
    const refresh = parameters.get('grant_type') === 'refresh_token';
    if (refresh) {
      refreshes++; assert.equal(parameters.get('refresh_token'), 'fixture-refresh');
      refreshStarted?.(); await refreshBlock;
    }
    else {
      assert.equal(parameters.get('redirect_uri'), authorization.searchParams.get('redirect_uri'));
      const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(parameters.get('code_verifier')!));
      assert.equal(Buffer.from(hash).toString('base64url'), authorization.searchParams.get('code_challenge'));
      if (fault === 'exchange') return Response.json({ error: 'invalid_grant' }, { status: 400 });
    }
    const claims: Record<string, string> = {};
    if (!refresh) claims.nonce = fault === 'nonce' ? 'wrong' : authorization.searchParams.get('nonce')!;
    const idToken = await new SignJWT(claims).setProtectedHeader({ alg: 'RS256', kid: 'fixture-key' })
      .setIssuer(fault === 'issuer' ? 'https://wrong.invalid' : ISSUER)
      .setAudience(fault === 'audience' ? 'different-client' : 'fixture-issued')
      .setSubject(fault === 'subject' && refresh ? 'different-account' : 'fixture-account')
      .setIssuedAt().setExpirationTime(fault === 'expired' ? Math.floor(Date.now() / 1000) - 3600 : '1h')
      .sign(fault === 'signature' ? wrong.privateKey : pair.privateKey);
    return Response.json({ access_token: refresh ? 'rotated-access' : 'fixture-access',
      refresh_token: refresh ? 'rotated-refresh' : 'fixture-refresh', token_type: 'Bearer', id_token: idToken,
      expires_in: 3600, ...(!refresh ? { scope: fault === 'scope' ? 'openid profile email' : SCOPES }
        : refreshScope !== undefined ? { scope: refreshScope } : {}) });
  };
  const provider = new Provider(request);
  const accounts = new Accounts(storage.store, provider, async destination => {
    authorization = new URL(destination);
    const callback = new URL(authorization.searchParams.get('redirect_uri')!);
    callback.searchParams.set('code', 'fixture-code');
    callback.searchParams.set('state', authorization.searchParams.get('state')!);
    if (authorization.searchParams.get('client_id') === 'dynamic_agent_client') callback.searchParams.set('client_id', 'fixture-issued');
    assert.equal((await fetch(callback)).status, 200);
  });
  return { ...storage, accounts, provider, get authorization() { return authorization; },
    get refreshes() { return refreshes; }, get revocations() { return revocations; },
    get revokedToken() { return revokedToken; },
    holdRefresh() {
      let finish!: () => void;
      refreshBlock = new Promise<void>(resolve => { finish = resolve; });
      const started = new Promise<void>(resolve => { refreshStarted = resolve; });
      return { started, finish };
    },
    setRefreshScope(scope: string) { refreshScope = scope; }, failRevocation() { revokeFails = true; } };
}

test('new registration validates a signed identity and returning sign-in reuses client and host IDs', async t => {
  const setupState = await setup(t);
  await setupState.accounts.signIn();
  const vault = await setupState.store.read(), first = setupState.authorization;
  assert.equal(first.searchParams.get('agent_name_hint'), 'NFLDB');
  assert.equal(first.searchParams.get('ext_agent_host_id'), vault.hostId);
  assert.equal(vault.accounts[0].subject, 'fixture-account');
  assert.equal((await setupState.accounts.view()).accounts[0].planEnabled, true);
  assert(!JSON.stringify(await setupState.accounts.view()).includes('fixture-access'));
  assert(!JSON.stringify(await setupState.accounts.view()).includes('fixture-refresh'));
  await setupState.accounts.signIn();
  assert.equal(setupState.authorization.searchParams.get('client_id'), 'fixture-issued');
  assert.equal(setupState.authorization.searchParams.has('agent_name_hint'), false);
  assert.equal(setupState.authorization.searchParams.get('ext_agent_host_id'), vault.hostId);
  assert.equal((await setupState.store.read()).accounts.length, 1);
});

for (const fault of ['nonce', 'audience', 'issuer', 'expired', 'signature'] as const) {
  test(`invalid ${fault} never activates credentials`, async t => {
    const state = await setup(t, fault);
    await assert.rejects(state.accounts.signIn());
    const vault = await state.store.read();
    assert.equal(vault.activeId, null);
    assert.equal(vault.accounts.length, 1);
    assert.equal(vault.accounts[0].credentials, undefined);
  });
}

test('identity-only permission is shown without enabling plan requests', async t => {
  const state = await setup(t, 'scope');
  await state.accounts.signIn();
  assert.equal((await state.accounts.view()).accounts[0].connected, true);
  assert.equal((await state.accounts.view()).accounts[0].planEnabled, false);
  await assert.rejects(state.accounts.accessToken(), /plan usage enabled/);
});

test('expired authorization code retains issued registration without granting access', async t => {
  const state = await setup(t, 'exchange');
  await assert.rejects(state.accounts.signIn());
  const vault = await state.store.read();
  assert.equal(vault.accounts[0].clientId, 'fixture-issued');
  assert.equal(vault.accounts[0].credentials, undefined);
});

test('parallel expiry checks perform one refresh and atomically retain the rotated grant', async t => {
  const state = await setup(t);
  await state.accounts.signIn();
  await state.store.update(vault => { vault.accounts[0].credentials!.expiresAt = Date.now() - 1000; });
  assert.deepEqual(await Promise.all(Array.from({ length: 5 }, () => state.accounts.accessToken())), Array(5).fill('rotated-access'));
  assert.equal(state.refreshes, 1);
  const credentials = (await state.store.read()).accounts[0].credentials!;
  assert.equal(credentials.refreshToken, 'rotated-refresh');
  assert(credentials.scopes.includes('chatgpt.tokens.use.direct'));
});

test('switching accounts during refresh keeps both rotated grants separate', async t => {
  const { store } = await storeForTest(t);
  const first = randomUUID(), second = randomUUID();
  await store.update(vault => {
    vault.activeId = first;
    vault.accounts = [first, second].map(id => ({
      id, clientId: id, subject: id, planAcknowledged: false,
      credentials: { accessToken: 'expired', refreshToken: id, idToken: id,
        expiresAt: Date.now() - 1000, scopes: SCOPES.split(' ') },
    }));
  });
  const provider = new Provider();
  let notifyStarted!: () => void, release!: () => void;
  const started = new Promise<void>(resolve => { notifyStarted = resolve; });
  const held = new Promise<void>(resolve => { release = resolve; });
  provider.refresh = async (clientId, previous) => {
    if (clientId === first) {
      notifyStarted();
      await held;
    }
    return { ...previous, accessToken: clientId, refreshToken: `rotated-${clientId}`, expiresAt: Date.now() + 3600000 };
  };
  const accounts = new Accounts(store, provider, async () => {});
  const stale = assert.rejects(accounts.accessToken(), /active account changed/i);
  await started;
  await accounts.select(second);
  const current = accounts.accessToken();
  // Queue behind the second token request's vault read before releasing the first.
  await store.read();
  release();
  await stale;
  assert.equal(await current, second);
  const vault = await store.read();
  assert.deepEqual(vault.accounts.map(account => account.credentials?.refreshToken),
    [`rotated-${first}`, `rotated-${second}`]);
});

test('a narrower refreshed grant disables plan access immediately', async t => {
  const state = await setup(t);
  await state.accounts.signIn();
  await state.store.update(vault => { vault.accounts[0].credentials!.expiresAt = Date.now() - 1000; });
  state.setRefreshScope('openid profile email');
  await assert.rejects(state.accounts.accessToken(), /no longer enabled/);
  assert.equal((await state.accounts.view()).accounts[0].planEnabled, false);
});

test('refresh cannot replace the verified identity', async t => {
  const state = await setup(t, 'subject');
  await state.accounts.signIn();
  await state.store.update(vault => { vault.accounts[0].credentials!.expiresAt = Date.now() - 1000; });
  await assert.rejects(state.accounts.accessToken());
  assert.equal((await state.store.read()).accounts[0].credentials!.accessToken, 'fixture-access');
});

test('sign-out retains registration, clears credentials and reports unconfirmed revocation', async t => {
  const state = await setup(t);
  await state.accounts.signIn();
  state.failRevocation();
  assert.match((await state.accounts.signOut())!, /not confirmed/);
  const vault = await state.store.read();
  assert.equal(vault.accounts[0].clientId, 'fixture-issued');
  assert.equal(vault.accounts[0].credentials, undefined);
  assert.equal(state.revocations, 1);
});

test('sign-out waits for renewal and revokes the newly rotated token', async t => {
  const state = await setup(t);
  await state.accounts.signIn();
  await state.store.update(vault => { vault.accounts[0].credentials!.expiresAt = Date.now() - 1000; });
  const held = state.holdRefresh();
  const access = state.accounts.accessToken();
  const stopped = assert.rejects(access, /account action|account changed/i);
  await held.started;
  const signedOut = state.accounts.signOut();
  held.finish();
  await stopped; await signedOut;
  assert.equal(state.revokedToken, 'rotated-refresh');
  assert.equal((await state.store.read()).accounts[0].credentials, undefined);
});

test('cancelling a consumer does not lose a rotated refresh token', async t => {
  const state = await setup(t);
  await state.accounts.signIn();
  await state.store.update(vault => { vault.accounts[0].credentials!.expiresAt = Date.now() - 1000; });
  const held = state.holdRefresh(), controller = new AbortController();
  const access = state.accounts.accessToken(controller.signal);
  const cancelled = assert.rejects(access, { name: 'AbortError' });
  await held.started; controller.abort(); held.finish();
  await cancelled;
  assert.equal((await state.store.read()).accounts[0].credentials!.refreshToken, 'rotated-refresh');
});
