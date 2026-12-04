import assert from 'node:assert/strict';
import { test } from 'node:test';
import { apiTarget, externalLink, serveApi } from '../src/hosted-api.js';

test('desktop statistics requests stay on the hosted read-only API', () => {
  for (const path of ['/api/seasons', '/api/schedule?season=2023', '/api/games/2023_01_BUF_MIA/lineup',
    '/api/games/2023_01_BUF_MIA/players/player-id/chart', '/api/players/player-id/receiving-splits?season=2023',
    '/api/teams/BUF/depth-chart?season=2023', '/api/search?q=https%3A%2F%2Fother.test']) {
    assert.equal(apiTarget('nfldb://app' + path, 'GET'), 'https://nfl-db.cloud.run' + path);
  }
  for (const url of ['nfldb://app/api/ask', 'nfldb://app/api/ask/stream', 'nfldb://app/api/seasons/2023/load',
    'nfldb://app/api/seasons/2023/progress', 'nfldb://app/api/teams/%2e%2e', 'nfldb://other/api/seasons',
    'nfldb://user@app/api/seasons', 'https://other.test/api/seasons', 'file:///api/seasons']) {
    assert.equal(apiTarget(url, 'GET'), null, url);
  }
  assert.equal(apiTarget('nfldb://app/api/seasons', 'POST'), null);
});

test('proxy preserves API errors and query strings without forwarding account headers or cookies', async () => {
  const response = await serveApi(new Request('nfldb://app/api/players/missing?season=2003', {
    headers: { Authorization: 'Bearer fixture-secret', Cookie: 'fixture-cookie' },
  }), async (url, options) => {
    assert.equal(url, 'https://nfl-db.cloud.run/api/players/missing?season=2003');
    assert.deepEqual(options?.headers, { Accept: 'application/json' });
    assert.equal(options?.credentials, 'omit'); assert.equal(options?.redirect, 'error');
    return Response.json({ detail: 'Player not found' }, { status: 404, headers: { 'Set-Cookie': 'must-not-forward' } });
  });
  assert.equal(response.status, 404);
  assert.deepEqual(await response.json(), { detail: 'Player not found' });
  assert.equal(response.headers.get('Set-Cookie'), null);
});

test('unsupported requests never reach the server and network failures have a readable error', async () => {
  let calls = 0;
  const fetcher = async () => { calls++; throw new Error('private upstream diagnostic'); };
  const denied = await serveApi(new Request('nfldb://app/api/ask/stream', { method: 'POST' }), fetcher);
  assert.equal(denied.status, 403); assert.equal(calls, 0);
  const offline = await serveApi(new Request('nfldb://app/api/seasons'), fetcher);
  assert.equal(offline.status, 502); assert.equal(calls, 1);
  assert.match((await offline.json()).detail, /internet connection/);
});

test('only the existing YouTube highlights destination can open outside the app', () => {
  const url = 'https://www.youtube.com/results?search_query=BUF%20MIA';
  assert.equal(externalLink(url), url);
  for (const url of ['file:///secret', 'javascript:alert(1)', 'http://www.youtube.com/results',
    'https://other.test/results', 'https://user@www.youtube.com/results', 'https://www.youtube.com:8000/results']) {
    assert.equal(externalLink(url), null);
  }
});
