import assert from 'node:assert/strict';
import { test } from 'node:test';
import { apiTarget, externalLink, serveApi } from '../src/hosted-api.js';

test('only the live scoreboard can reach the hosted API', () => {
  const live = '/api/live/scoreboard';
  assert.equal(apiTarget('nfldb://app' + live, 'GET'), 'https://nfl-db.cloud.run' + live);
  for (const url of ['nfldb://app/api/ask', 'nfldb://app/api/ask/stream', 'nfldb://app/api/standings',
    'nfldb://app/api/seasons', 'nfldb://app/api/schedule?season=2023', 'nfldb://app/api/search?q=BUF',
    'nfldb://app/api/leaders', 'nfldb://app/api/wpa-leaders', 'nfldb://app/api/power-rankings',
    'nfldb://app/api/players/player-id', 'nfldb://app/api/players/player-id/comparables',
    'nfldb://app/api/players/player-id/receiving-splits', 'nfldb://app/api/team-analytics',
    'nfldb://app/api/games/2023_01_BUF_MIA', 'nfldb://app/api/games/2023_01_BUF_MIA/lineup',
    'nfldb://app/api/games/2023_01_BUF_MIA/ratings', 'nfldb://app/api/games/2023_01_BUF_MIA/players/player-id/chart',
    'nfldb://app/api/teams/BUF', 'nfldb://app/api/teams/BUF/roster', 'nfldb://app/api/teams/BUF/splits',
    'nfldb://app/api/teams/BUF/depth-chart', 'nfldb://app/api/teams/BUF/injuries',
    'nfldb://app/api/seasons/2023/load',
    'nfldb://app/api/seasons/2023/progress', 'nfldb://app/api/teams/%2e%2e', 'nfldb://other' + live,
    'nfldb://user@app' + live, 'https://other.test' + live, 'file://' + live]) {
    assert.equal(apiTarget(url, 'GET'), null, url);
  }
  assert.equal(apiTarget('nfldb://app' + live, 'POST'), null);
});

test('proxy preserves API errors and query strings without forwarding account headers or cookies', async () => {
  const response = await serveApi(new Request('nfldb://app/api/live/scoreboard?season=2003', {
    headers: { Authorization: 'Bearer fixture-secret', Cookie: 'fixture-cookie' },
  }), async (url, options) => {
    assert.equal(url, 'https://nfl-db.cloud.run/api/live/scoreboard?season=2003');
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
  const offline = await serveApi(new Request('nfldb://app/api/live/scoreboard'), fetcher);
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
