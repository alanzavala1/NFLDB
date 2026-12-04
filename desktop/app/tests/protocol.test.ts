import assert from 'node:assert/strict';
import { resolve } from 'node:path';
import { test } from 'node:test';
import { APP_URL, rendererFile, trustedDocument } from '../src/protocol.js';

test('only bundled assets under the renderer root can be served', () => {
  const root = resolve('renderer-fixture');
  assert.equal(rendererFile(root, APP_URL, 'GET'), resolve(root, 'index.html'));
  assert.equal(rendererFile(root, 'nfldb://app/assets/app.js', 'GET'), resolve(root, 'assets/app.js'));
  for (const url of ['nfldb://other/index.html', 'file:///secrets', 'nfldb://app/%2e%2e%5csecrets',
    'nfldb://app/%00', 'nfldb://user@app/index.html', 'not a url']) {
    assert.equal(rendererFile(root, url, 'GET'), null, url);
  }
  assert.equal(rendererFile(root, APP_URL, 'POST'), null);
});

test('IPC is restricted to this window main document', () => {
  assert(trustedDocument(APP_URL, true, true));
  assert(trustedDocument('nfldb://app/#/settings', true, true));
  assert(trustedDocument('nfldb://app/#/splits?season=2023', true, true));
  assert(!trustedDocument(APP_URL, false, true));
  assert(!trustedDocument(APP_URL, true, false));
  assert(!trustedDocument('https://example.com', true, true));
  assert(!trustedDocument('nfldb://app/other.html', true, true));
  assert(!trustedDocument('nfldb://app/?file=other#/settings', true, true));
});
