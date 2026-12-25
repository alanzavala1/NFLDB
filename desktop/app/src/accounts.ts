import { randomUUID } from 'node:crypto';
import * as oidc from 'openid-client';
import { listenForCallback } from './callback.js';
import { DesktopError } from './errors.js';
import { PLAN_SCOPE, Provider } from './provider.js';
import { SecureStore, type Account, type Credentials } from './secure-store.js';
import type { AccountView } from './contracts.js';

export class Accounts {
  private attempt?: AbortController;
  private readonly refreshes = new Map<string, Promise<string>>();
  private epoch = 0;
  private signingOut = false;
  constructor(private readonly store: SecureStore, private readonly provider: Provider,
    private readonly openBrowser: (url: string) => Promise<void>) {}

  async view() {
    const vault = await this.store.read();
    const accounts: AccountView[] = vault.accounts.map(account => ({
      id: account.id, label: `${account.email || account.name || 'ChatGPT connection'} · ${account.id.slice(0, 6)}`,
      ...(account.email ? { email: account.email } : {}),
      connected: !!account.credentials,
      planEnabled: !!account.credentials?.scopes.includes(PLAN_SCOPE),
    }));
    return { accounts, activeId: vault.activeId,
      planAcknowledged: !!vault.accounts.find(account => account.id === vault.activeId)?.planAcknowledged };
  }

  cancel(): void { this.attempt?.abort(); }

  async signIn(addAccount = false): Promise<void> {
    if (this.attempt || this.signingOut) throw new DesktopError('account_busy', 'Finish or cancel the current account action first.');
    const controller = new AbortController();
    this.attempt = controller;
    this.epoch++;
    let callback: Awaited<ReturnType<typeof listenForCallback>> | undefined;
    try {
      // Let a rotating grant settle before starting another authorization for it.
      await Promise.allSettled(this.refreshes.values());
      controller.signal.throwIfAborted();
      const vault = await this.store.read();
      const selected = addAccount ? undefined : vault.accounts.find(account => account.id === vault.activeId);
      const accountId = selected?.id || randomUUID();
      const state = oidc.randomState(), nonce = oidc.randomNonce(), verifier = oidc.randomPKCECodeVerifier();
      callback = await listenForCallback(state, controller.signal, selected?.clientId);
      const authorization = await this.provider.authorization({ clientId: selected?.clientId,
        hostId: vault.hostId, redirectUri: callback.redirectUri, state, nonce, verifier,
        idTokenHint: selected?.credentials?.idToken, signal: controller.signal });
      controller.signal.throwIfAborted();
      await this.openBrowser(authorization.href);
      const received = await callback.result;
      controller.signal.throwIfAborted();
      // Retain an issued registration even when the following code exchange expires.
      await this.store.update(next => {
        if (!next.accounts.some(account => account.id === accountId)) {
          next.accounts.push({ id: accountId, clientId: received.clientId, planAcknowledged: false });
        }
      });
      const identity = await this.provider.exchange({ clientId: received.clientId, callback: received.url,
        state, nonce, verifier, signal: controller.signal });
      controller.signal.throwIfAborted();
      if (selected?.subject && identity.subject !== selected.subject) {
        throw new DesktopError('account_mismatch', 'The signed-in account did not match the selected connection.');
      }
      await this.store.update(next => {
        const account = next.accounts.find(value => value.id === accountId)!;
        Object.assign(account, identity);
        next.activeId = accountId;
      });
    } finally { callback?.close(); this.attempt = undefined; }
  }

  async select(id: string): Promise<void> {
    if (this.attempt || this.signingOut) throw new DesktopError('account_busy', 'Finish the current account action first.');
    this.epoch++;
    await this.store.update(vault => {
      if (!vault.accounts.some(account => account.id === id)) throw new DesktopError('unknown_account', 'Choose a saved connection.');
      vault.activeId = id;
    });
  }

  async acknowledge(): Promise<void> {
    await this.store.update(vault => {
      const active = vault.accounts.find(account => account.id === vault.activeId);
      if (active?.credentials?.scopes.includes(PLAN_SCOPE)) active.planAcknowledged = true;
    });
  }

  async signOut(): Promise<string | undefined> {
    this.cancel(); this.signingOut = true;
    try { return await this.finishSignOut(); }
    finally { this.signingOut = false; }
  }

  private async finishSignOut(): Promise<string | undefined> {
    // Revoke the latest rotated refresh token, not an older token read mid-refresh.
    await Promise.allSettled(this.refreshes.values());
    this.epoch++;
    const vault = await this.store.read();
    const active = vault.accounts.find(account => account.id === vault.activeId);
    let notice: string | undefined;
    try {
      if (active?.credentials?.refreshToken) await this.provider.revoke(active.clientId, active.credentials.refreshToken);
    } catch { notice = 'Signed out locally. Remote revocation was not confirmed; you can disconnect NFLDB in ChatGPT usage settings.'; }
    if (active) await this.store.update(next => {
      const account = next.accounts.find(value => value.id === active.id)!;
      delete account.credentials;
      account.planAcknowledged = false;
    });
    return notice;
  }

  async accessToken(signal?: AbortSignal): Promise<string> {
    if (this.attempt || this.signingOut) throw new DesktopError('account_busy', 'An account action is in progress.');
    const epoch = this.epoch;
    const vault = await this.store.read();
    signal?.throwIfAborted();
    if (epoch !== this.epoch) throw new DesktopError('account_changed', 'The active account changed.');
    const active = vault.accounts.find(account => account.id === vault.activeId);
    if (!active?.credentials?.scopes.includes(PLAN_SCOPE)) {
      throw new DesktopError('plan_not_enabled', 'Connect a ChatGPT account with plan usage enabled.');
    }
    if (active.credentials.expiresAt > Date.now() + 60_000) return active.credentials.accessToken;
    // A previous account may still be rotating its grant after a switch.
    let pending = this.refreshes.get(active.id);
    if (!pending) {
      pending = this.refresh(active, active.credentials).finally(() => this.refreshes.delete(active.id));
      this.refreshes.set(active.id, pending);
    }
    const token = await pending;
    signal?.throwIfAborted();
    if (this.signingOut || this.attempt) throw new DesktopError('account_busy', 'An account action is in progress.');
    if (epoch !== this.epoch) throw new DesktopError('account_changed', 'The active account changed.');
    return token;
  }

  private async refresh(active: Account, previous: Credentials): Promise<string> {
    // A cancelled consumer stops receiving results; renewal still finishes so a
    // rotated refresh token is not lost after the server invalidates its predecessor.
    const credentials = await this.provider.refresh(active.clientId, previous, active.subject!);
    await this.store.update(vault => {
      const account = vault.accounts.find(account => account.id === active.id);
      if (!account?.credentials || account.credentials.refreshToken !== previous.refreshToken) {
        throw new DesktopError('account_changed', 'The account credentials changed.');
      }
      account.credentials = credentials;
    });
    if (!credentials.scopes.includes(PLAN_SCOPE)) throw new DesktopError('plan_not_enabled', 'ChatGPT plan usage is no longer enabled for this connection.');
    return credentials.accessToken;
  }
}
