import { _electron as electron, expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { access, mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';

const require = createRequire(import.meta.url);

test('the shared statistics views and search use a verified local release offline', async ({}, info) => {
  const directory = info.outputPath('desktop data Ω');
  const release = join(directory, 'release');
  const packaged = process.env.NFLDB_DESKTOP_TEST_EXECUTABLE;
  const args = [`--user-data-dir=${directory}`, '--host-resolver-rules=MAP * ~NOTFOUND'];
  const env = packaged ? Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    ['APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP'].includes(key.toUpperCase()))) : process.env;
  // The test runner can build the fixture. The packaged app cannot use its development tools.
  if (packaged) env.PATH = join(process.env.SystemRoot ?? 'C:\\Windows', 'System32');
  await mkdir(directory, { recursive: true });
  const application = await electron.launch({
    executablePath: packaged || require('electron'),
    args: packaged ? args : [process.cwd(), ...args],
    cwd: packaged ? directory : process.cwd(),
    env: { ...env, NFLDB_DESKTOP_HIDE_WINDOW: '1' },
  });
  try {
    const page = await application.firstWindow();
    expect(await application.evaluate(({ app }) => ({
      isPackaged: app.isPackaged, userData: app.getPath('userData'),
    }))).toEqual({ isPackaged: Boolean(packaged), userData: directory });
    if (packaged) {
      const resources = await application.evaluate(() => process.resourcesPath);
      await expect(access(join(resources, 'nfldb-runtime-check'))).rejects.toMatchObject({ code: 'ENOENT' });
    }
    await application.evaluate(({ net }) => {
      const original = net.fetch;
      net.fetch = (input, options) => {
        if (!String(input).startsWith('file:')) return Promise.reject(new Error('Network disabled in test'));
        return original(input, options);
      };
    });
    await application.context().setOffline(true);
    await page.getByRole('link', { name: 'Standings', exact: true }).click();
    const missing = page.getByText(/Place a verified NFLDB release/);
    await expect(missing).toBeVisible();
    await expect(missing).toContainText(release);

    execFileSync('uv', ['run', '--locked', 'python', resolve('tests/desktop/create_standings_release.py'), release],
      { cwd: '../runtime', windowsHide: true });
    const marker = join(release, 'release.json');
    const manifest = await readFile(marker, 'utf8');
    const digest = () => readFile(join(release, 'nfl.duckdb')).then(data => createHash('sha256').update(data).digest('hex'));
    const before = await digest();
    await writeFile(marker, manifest.replace(before, '0'.repeat(64)));
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(page.getByText(/The local NFLDB release could not be read or verified/)).toBeVisible();

    await writeFile(marker, manifest);
    await page.getByRole('button', { name: 'Try again' }).click();
    const season = page.getByRole('combobox', { name: 'Season' });
    await expect(season).toHaveValue('2024');
    await page.emulateMedia({ colorScheme: 'light' });
    await expect(season).toHaveCSS('color-scheme', 'dark');
    await expect(season.locator('option[value="2024"]')).toHaveCSS('background-color', 'rgb(27, 26, 38)');
    await expect(page.getByRole('row').filter({ has: page.getByRole('link', { name: 'BUF BUF', exact: true }) })).toContainText('31');
    await expect(page.getByText('2024 Playoffs', { exact: true })).toBeVisible();
    const built = page.getByText(/^Prepared /).locator('time');
    const coverage = page.getByText(/^Results through /).locator('time');
    await expect(built).toHaveAttribute('datetime', '2025-01-16T15:00:00Z');
    await expect(coverage).toHaveAttribute('datetime', '2025-01-12');
    await season.selectOption('2023');
    const patriots = page.getByRole('row').filter({ has: page.getByRole('link', { name: 'NE NE', exact: true }) });
    await expect(patriots).toContainText('15');
    await expect(coverage).toHaveAttribute('datetime', '2023-09-10');
    await expect(built).toHaveAttribute('datetime', '2025-01-16T15:00:00Z');
    await page.reload();
    await expect(season).toHaveValue('2023');
    await expect(patriots).toBeVisible();
    await page.getByRole('link', { name: 'Scores', exact: true }).click();
    await expect(page.getByText('Saved scores and schedule')).toBeVisible();
    await page.getByRole('button', { name: 'W2', exact: true }).click();
    await expect(page.getByRole('link', { name: 'Gamebook' })).toHaveAttribute('href', '#/games/2024_02_BUF_MIA');
    await expect(page.getByText('31', { exact: true })).toBeVisible();
    await expect(page.getByText('FINAL', { exact: true })).toBeVisible();
    await page.getByRole('link', { name: 'Gamebook' }).click();
    await expect(page.getByText('Team Stats', { exact: true })).toBeVisible();
    await expect(page.getByText('220', { exact: true }).first()).toBeVisible();
    await page.getByRole('button', { name: 'Lineup', exact: true }).click();
    await page.getByRole('button', { name: 'Bills ball', exact: true }).click();
    const quarterback = page.getByRole('button', { name: 'Fixture Quarterback, QB', exact: true });
    await expect(quarterback.getByText('8.2', { exact: true })).toBeVisible();
    await expect(page.getByText('O-line unit', { exact: true })).toBeVisible();
    await quarterback.click();
    const chart = page.getByRole('dialog', { name: 'Fixture Quarterback game chart' });
    await expect(chart.getByText('Passing yards', { exact: true })).toBeVisible();
    await expect(chart.getByText('220', { exact: true })).toBeVisible();
    await chart.getByRole('button', { name: 'Close player chart' }).click();
    const localGame = '/api/games/2024_02_BUF_MIA';
    const [ratings, chartData] = await page.evaluate(async gamePath => Promise.all(
      ['/ratings', '/players/fixture-qb/chart'].map(async suffix => (await fetch(gamePath + suffix)).json()),
    ), localGame);
    expect(ratings).toEqual([expect.objectContaining({ player_id: 'fixture-qb', rating: 8.2 })]);
    expect(chartData.events).toEqual([expect.objectContaining({ outcome: 'Complete', yards: 20 })]);
    const missingPlayer = await page.evaluate(async gamePath => {
      const response = await fetch(gamePath + '/players/unknown/chart');
      return { status: response.status, detail: (await response.json()).detail };
    }, localGame);
    expect(missingPlayer).toEqual({ status: 404, detail: 'Player unknown not found for game 2024_02_BUF_MIA' });
    const savedGame = await page.evaluate(async () => (
      await fetch('/api/games/2024_02_BUF_MIA')
    ).json());
    expect(savedGame.away[0]).toMatchObject({ player_name: 'Fixture Quarterback', pass_yards: 220 });

    const bills = page.getByRole('link', { name: /Buffalo Bills/ }).first();
    await expect(bills).toHaveAttribute('href', '#/teams/BUF?season=2024');
    await bills.click();
    await expect(page.getByText('2024 Season', { exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Team Analytics' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Situational Splits' })).toBeVisible();
    await expect(page.getByText('Starting Lineup', { exact: true })).toBeVisible();
    await expect(page.getByText('Week 2 Injury Report', { exact: true })).toBeVisible();
    await expect(page.getByText('Fixture Injury', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Roster', exact: true }).click();
    await expect(page.getByText('2024 Roster', { exact: true })).toBeVisible();
    await expect(page.getByText('Quarterbacks', { exact: true })).toBeVisible();
    await page.getByRole('link', { name: /Fixture Quarterback/ }).click();
    await expect(page).toHaveURL(/#\/players\/fixture-qb$/);
    await expect(page.getByRole('img', { name: 'Fixture Quarterback' })).toHaveAttribute('src', /^data:image\/png/);
    await expect(page.getByRole('link', { name: /Fixture Comparable/ })).toBeVisible();
    const playerGame = page.getByRole('link', { name: '@ MIA', exact: true });
    await expect(playerGame.locator('xpath=ancestor::tr')).toContainText('220');
    await playerGame.click();
    await expect(page).toHaveURL(/#\/games\/2024_02_BUF_MIA$/);
    await page.getByRole('link', { name: /Buffalo Bills/ }).first().click();
    await page.getByRole('button', { name: /^2023/ }).click();
    await expect(page.getByText('2023 Season', { exact: true })).toBeVisible();
    await expect(page.getByText('No starting lineup is available for this season.')).toBeVisible();
    await page.getByRole('button', { name: /^2024/ }).click();
    await page.locator('a[href="#/games/2024_19_DEN_BUF"]').click();
    await expect(page).toHaveURL(/#\/games\/2024_19_DEN_BUF$/);
    await expect(page.getByRole('link', { name: /Denver Broncos/ })).toBeVisible();
    expect(await page.evaluate(async () => (await fetch('/api/teams/BUF/injuries?week=invalid')).status)).toBe(422);

    await page.getByRole('button', { name: /Search/ }).click();
    const search = page.getByRole('dialog', { name: 'Search players or teams' });
    await search.getByRole('textbox').fill('Fixture Quarterback');
    await search.getByRole('button', { name: /Fixture Quarterback/ }).click();
    await expect(page).toHaveURL(/#\/players\/fixture-qb$/);
    await page.getByRole('link', { name: 'Leaders', exact: true }).click();
    await page.getByRole('button', { name: 'By Position', exact: true }).click();
    await expect(page.getByRole('link', { name: 'Fixture Quarterback', exact: true }).first()).toBeVisible();
    await page.getByRole('button', { name: 'Stat Leaders', exact: true }).click();
    await page.getByRole('button', { name: 'WPA', exact: true }).click();
    await expect(page.getByText('No WPA data for 2024.')).toBeVisible();

    await page.evaluate(() => { location.hash = '/splits?p=fixture-qb&cat=passing&season=2024'; });
    await expect(page.getByRole('link', { name: 'Fixture Quarterback game logs →' })).toBeVisible();
    await expect(page.getByText(/Passing splits have not been verified/)).toBeVisible();
    await page.getByRole('button', { name: 'Receiving', exact: true }).click();
    await expect(page.getByRole('complementary', { name: 'Receiving coverage' })).toBeVisible();
    await page.getByRole('button', { name: 'Defense', exact: true }).click();
    await expect(page.getByText('No split statistics for this selection.').first()).toBeVisible();
    await page.evaluate(() => { location.hash = '/splits?mode=teams&t=BUF&season=2024'; });
    await expect(page.getByText('Buffalo Bills', { exact: true }).first()).toBeVisible();
    const powerRanks = await page.evaluate(async () => (await fetch('/api/power-rankings?season=2024')).json());
    expect(powerRanks).toEqual([{ team: 'BUF', rank: 1, record: '1-0', net_epa_play: 0.15, movement: null }]);

    await page.evaluate(() => { location.hash = '/players/missing-from-snapshot'; });
    await expect(page.getByRole('alert')).toContainText('This player is unavailable in the installed snapshot.');
    expect(await page.evaluate(async () => (await fetch('/api/players/fixture-qb/comparables?n=0')).status)).toBe(422);

    await page.getByRole('link', { name: 'Scores', exact: true }).click();
    // The Scores season menu sits in a sidebar hidden below 1100px; CI screens are narrower.
    await page.evaluate(() => { location.hash = '/?season=2023'; });
    await expect(page.getByRole('link', { name: 'Gamebook' })).toHaveAttribute('href', '#/games/2023_01_NE_NYJ');
    await expect(coverage).toHaveAttribute('datetime', '2023-09-10');
    expect(await page.evaluate(() => navigator.onLine)).toBe(false);
    await page.getByRole('link', { name: 'Gamebook' }).click();
    await expect(page.getByText('Detailed stats are unavailable in this snapshot.')).toBeVisible();
    await page.getByRole('button', { name: 'Lineup', exact: true }).click();
    await expect(page.getByText('No lineup data is available for this game.')).toBeVisible();
    await page.getByRole('link', { name: 'Scores', exact: true }).click();

    await page.evaluate(() => { location.hash = '/?season=2024'; });
    await page.getByRole('button', { name: 'DIV', exact: true }).click();
    await expect(page.getByText('Preview', { exact: true })).toBeVisible();
    await page.getByRole('link', { name: 'Gamebook' }).click();
    await expect(page.getByText('No final score in this snapshot.')).toBeVisible();
    await page.getByRole('link', { name: 'Scores', exact: true }).click();
    await page.getByRole('button', { name: 'DIV', exact: true }).click();
    await application.evaluate(({ net }) => {
      const original = net.fetch;
      let polls = 0;
      net.fetch = (input, options) => {
        if (String(input) !== 'https://nfl-db.cloud.run/api/live/scoreboard') return original(input, options);
        const inProgress = ++polls === 1;
        return Promise.resolve(Response.json({
          games: [{ game_id: '2024_20_BUF_BAL', state: inProgress ? 'in' : 'post',
            period: inProgress ? 3 : 4, clock: inProgress ? '5:42' : '0:00',
            away_score: 14, home_score: inProgress ? 17 : 24 }],
          source: 'live', poll_after: inProgress ? 3 : null, fetched_at: new Date().toISOString(),
        }));
      };
    });
    await application.context().setOffline(false);
    await page.evaluate(() => window.dispatchEvent(new Event('online')));
    await expect(page.getByText('Q3 · 5:42', { exact: true })).toBeVisible();
    await expect(page.getByText('FINAL · Online', { exact: true })).toBeVisible({ timeout: 10_000 });
    await application.context().setOffline(true);
    await page.evaluate(() => window.dispatchEvent(new Event('offline')));
    await expect(page.getByText('Preview', { exact: true })).toBeVisible();

    await page.evaluate(() => { location.hash = '/games/missing-from-snapshot'; });
    const missingGame = page.getByRole('alert').filter({ hasText: 'This game is unavailable in the installed snapshot.' });
    await expect(missingGame).toBeVisible();
    await application.context().setOffline(false);
    await page.evaluate(() => window.dispatchEvent(new Event('online')));
    await page.reload();
    expect(await page.evaluate(() => navigator.onLine)).toBe(true);
    await expect(missingGame).toBeVisible();
    expect(await page.evaluate(async () => (await fetch('/api/games/missing-from-snapshot')).status)).toBe(404);

    expect(await page.evaluate(async () => (await fetch('/api/standings?season=invalid')).status)).toBe(422);
    expect(await page.evaluate(async () => (await fetch('/api/schedule', { method: 'POST' })).status)).toBe(403);
    expect(await page.evaluate(async () => (await fetch('/api/games/2024_02_BUF_MIA', { method: 'POST' })).status)).toBe(403);
    expect(await digest()).toBe(before);
    await expect(access(join(release, 'nfl.duckdb.wal'))).rejects.toMatchObject({ code: 'ENOENT' });
  } finally { await application.close(); }
});
