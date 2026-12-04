import assert from 'node:assert/strict';
import { test } from 'node:test';
import { callbackClient, listenForCallback } from '../src/callback.js';

const url = (query: string) => new URL(`http://127.0.0.1:1234/auth/callback?${query}`);

test('dynamic registration requires a unique issued client and the pending state', () => {
  assert.equal(callbackClient(url('state=s&code=c&client_id=oaiapp_1'), 's'), 'oaiapp_1');
  for (const query of ['state=wrong&code=c&client_id=oaiapp_1', 'state=s&state=s&code=c&client_id=oaiapp_1',
    'state=s&code=c', 'state=s&code=c&client_id=dynamic_agent_client', 'state=s&client_id=oaiapp_1']) {
    assert.throws(() => callbackClient(url(query), 's'));
  }
});

test('returning callback cannot replace the selected registration', () => {
  assert.equal(callbackClient(url('state=s&code=c'), 's', 'issued'), 'issued');
  assert.throws(() => callbackClient(url('state=s&code=c&client_id=other'), 's', 'issued'));
  assert.throws(() => callbackClient(url('state=wrong&error=access_denied'), 's'), /state did not match/);
  assert.throws(() => callbackClient(url('state=s&error=access_denied'), 's'), /declined/);
});

test('loopback listener ignores wrong path/state and accepts only the bound attempt', async () => {
  const controller = new AbortController();
  const listener = await listenForCallback('expected', controller.signal);
  try {
    assert.equal(new URL(listener.redirectUri).hostname, '127.0.0.1');
    assert.equal((await fetch(listener.redirectUri.replace('/auth/callback', '/callback'))).status, 404);
    assert.equal((await fetch(`${listener.redirectUri}?state=wrong&code=bad&client_id=issued`)).status, 400);
    assert.equal((await fetch(listener.redirectUri, { method: 'POST' })).status, 404);
    assert.equal((await fetch(`${listener.redirectUri}?state=expected&code=good&client_id=issued`)).status, 200);
    const result = await listener.result;
    assert.equal(result.clientId, 'issued');
    assert.equal(result.url.searchParams.get('code'), 'good');
  } finally { listener.close(); }
});

test('cancellation and timeout reject the pending attempt', async () => {
  const controller = new AbortController();
  const cancelled = await listenForCallback('state', controller.signal);
  controller.abort();
  await assert.rejects(cancelled.result, /cancelled/);
  const timed = await listenForCallback('state', new AbortController().signal, undefined, 20);
  await assert.rejects(timed.result, /timed out/);
});
