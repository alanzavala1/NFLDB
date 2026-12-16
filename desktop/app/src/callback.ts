import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { DesktopError } from './errors.js';

export const DYNAMIC_CLIENT = 'dynamic_agent_client';
export const CALLBACK_PATH = '/auth/callback';

export function callbackClient(url: URL, state: string, existingClient?: string): string {
  for (const key of ['state', 'code', 'client_id', 'error']) {
    if (url.searchParams.getAll(key).length > 1) throw new DesktopError('callback_invalid', 'Invalid sign-in callback.');
  }
  if (url.searchParams.get('state') !== state) throw new DesktopError('state_mismatch', 'Sign-in state did not match.');
  if (url.searchParams.has('error')) throw new DesktopError('sign_in_declined', 'Sign-in was declined or cancelled.');
  const returnedClient = url.searchParams.get('client_id');
  const client = returnedClient || existingClient;
  if (!client || client === DYNAMIC_CLIENT || client.length > 256 || (existingClient && client !== existingClient)) {
    throw new DesktopError('client_mismatch', 'The sign-in registration did not match.');
  }
  if (!url.searchParams.get('code')) throw new DesktopError('callback_invalid', 'Sign-in returned no authorization code.');
  return client;
}

export async function listenForCallback(state: string, signal: AbortSignal, existingClient?: string, timeoutMs = 600_000) {
  let resolve!: (value: { url: URL; clientId: string }) => void;
  let reject!: (reason: unknown) => void;
  const result = new Promise<{ url: URL; clientId: string }>((yes, no) => { resolve = yes; reject = no; });
  void result.catch(() => undefined);
  let settled = false;
  let redirectUri = '';
  const server = createServer((request, response) => {
    response.setHeader('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'");
    response.setHeader('Cache-Control', 'no-store');
    response.setHeader('Connection', 'close');
    let url: URL;
    try { url = new URL(request.url || '/', redirectUri); }
    catch { response.writeHead(400).end('Invalid callback'); return; }
    if (settled || request.method !== 'GET' || request.headers.host !== new URL(redirectUri).host ||
        url.origin !== new URL(redirectUri).origin || url.pathname !== CALLBACK_PATH || (request.url?.length || 0) > 8192) {
      response.writeHead(404).end('Not found'); return;
    }
    try {
      const clientId = callbackClient(url, state, existingClient);
      settled = true;
      response.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' }).end('Return to NFLDB. Your connection is being checked.');
      close(); resolve({ url, clientId });
    } catch (error) {
      response.writeHead(400).end('Sign-in could not be accepted. Return to NFLDB.');
      if (error instanceof DesktopError && error.code === 'sign_in_declined') { settled = true; close(); reject(error); }
    }
  });
  const cancel = () => { if (!settled) { settled = true; close(); reject(new DesktopError('cancelled', 'Sign-in cancelled.')); } };
  const timer = setTimeout(() => { if (!settled) { settled = true; close(); reject(new DesktopError('sign_in_timeout', 'Sign-in timed out. Please try again.')); } }, timeoutMs);
  timer.unref();
  function close() {
    clearTimeout(timer); signal.removeEventListener('abort', cancel);
    server.close(); server.closeIdleConnections();
  }
  await new Promise<void>((yes, no) => { server.once('error', no); server.listen(0, '127.0.0.1', yes); });
  redirectUri = `http://127.0.0.1:${(server.address() as AddressInfo).port}${CALLBACK_PATH}`;
  signal.addEventListener('abort', cancel, { once: true });
  if (signal.aborted) cancel();
  return { redirectUri, result, close: cancel };
}
