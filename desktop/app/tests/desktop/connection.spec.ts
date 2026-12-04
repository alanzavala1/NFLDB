import { _electron as electron, expect, test } from '@playwright/test';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { isAbsolute, join, relative } from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

test('shared web pages, hash navigation and account bridge work inside Electron', async ({}, info) => {
  const directory = await mkdtemp(join(tmpdir(), 'nfldb-electron-test-'));
  if (!process.env.NFLDB_DESKTOP_RUNTIME) throw new Error('Set NFLDB_DESKTOP_RUNTIME to a verified bundle folder.');
  const application = await electron.launch({ executablePath: require('electron'), args: [process.cwd()],
    env: { ...process.env, NFLDB_DESKTOP_DATA_DIR: directory, NFLDB_DESKTOP_HIDE_WINDOW: '1' } });
  try {
    // Replace the hosted HTTP transport, not the shared React pages or custom protocol.
    await application.evaluate(({ net }) => {
      const original = net.fetch;
      net.fetch = async (input, options) => {
        const url = new URL(typeof input === 'string' ? input : input.url);
        if (url.origin !== 'https://nfl-db.cloud.run') return original(input, options);
        const game = { game_id: '2023_01_BUF_MIA', season: 2023, week: 1, game_type: 'REG',
          gameday: '2023-09-10', gametime: '13:00', away_team: 'BUF', home_team: 'MIA',
          away_score: 24, home_score: 17, away_qb_name: null, home_qb_name: null,
          spread_line: null, total_line: null, roof: null, surface: null, temp: null,
          wind: null, stadium: null, overtime: null, div_game: 1 };
        const responses: Record<string, unknown> = {
          '/api/seasons': [{ season: 2023, status: 'loaded' }],
          '/api/schedule': [{ week: 1, games: [game] }],
          '/api/live/scoreboard': { games: [], source: 'schedule', poll_after: null, fetched_at: '2023-09-11T12:00:00Z' },
          '/api/standings': [], '/api/leaders': [], '/api/power-rankings': [],
          '/api/search': [{ type: 'team', id: 'BUF', name: 'Buffalo Bills', position: null, team: 'BUF', headshot_url: null }],
        };
        return url.pathname in responses ? Response.json(responses[url.pathname])
          : Response.json({ detail: 'Unexpected test request' }, { status: 404 });
      };
    });
    const page = await application.firstWindow();
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await expect(page.getByRole('navigation')).toBeVisible();
    await page.waitForLoadState('load');
    await page.reload();
    await expect(page.getByRole('navigation')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Scores', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Ask NFLDB', exact: true })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Gamebook', exact: true })).toHaveAttribute('href', '#/games/2023_01_BUF_MIA');
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe('rgb(14, 13, 21)');
    await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].showInactive());
    await page.screenshot({ path: info.outputPath('scores-desktop.png'), fullPage: true });

    await page.getByRole('link', { name: 'Standings', exact: true }).click();
    await expect(page).toHaveURL(/#\/standings$/);
    await expect(page.getByText('No standings data for 2023.')).toBeVisible();
    await page.reload();
    await expect(page.getByRole('combobox', { name: 'Season' })).toHaveValue('2023');
    await page.getByRole('link', { name: 'Leaders', exact: true }).click();
    await expect(page).toHaveURL(/#\/leaders$/);
    await page.getByRole('link', { name: 'Splits', exact: true }).click();
    await expect(page.getByText('Compare anyone, in any situation', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: /Search/ }).click();
    const search = page.getByRole('dialog', { name: 'Search players or teams' });
    await search.getByRole('textbox').fill('BUF');
    await expect(search.getByText('Buffalo Bills', { exact: true })).toBeVisible();
    await page.keyboard.press('Escape');

    await page.getByRole('link', { name: 'Account', exact: true }).click();
    await expect(page).toHaveURL(/#\/settings$/);
    await expect(page.getByRole('heading', { name: 'Account', exact: true })).toBeVisible();
    await expect(page.getByText('Not connected', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Continue with ChatGPT' })).toBeVisible();
    await expect(page.getByText('Bundled data check')).toHaveCount(0);
    await page.reload();
    await expect(page.getByText('Not connected', { exact: true })).toBeVisible();
    await page.screenshot({ path: info.outputPath('account-desktop.png'), fullPage: true });
    await page.setViewportSize({ width: 740, height: 740 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath('account-narrow.png'), fullPage: true });

    const surface = await page.evaluate(() => ({ bridge: Object.keys(window.nfldb!),
      require: typeof (window as unknown as { require?: unknown }).require,
      process: typeof (window as unknown as { process?: unknown }).process }));
    expect(surface.require).toBe('undefined'); expect(surface.process).toBe('undefined');
    expect(surface.bridge).not.toContain('invoke'); expect(surface.bridge).not.toContain('accessToken');
    expect(surface.bridge).not.toContain('research');
    const disk = await readFile(join(directory, 'credentials.enc'));
    expect(disk.toString('utf8')).not.toContain('hostId');
    expect(await page.evaluate(async () => {
      try { await fetch('https://api.openai.com/v1/models'); return false; } catch { return true; }
    })).toBe(true);
    expect(await page.evaluate(async () => (await fetch('/api/ask/stream', { method: 'POST' })).status)).toBe(403);
    await page.evaluate(() => window.nfldb!.runFixture());
    const rows = await page.evaluate(async () => (await window.nfldb!.state()).fixture?.rows);
    expect(rows?.map(row => row.catch_rate_pct)).toEqual([20, 75]);
    const rejected = await application.evaluate(async ({ BrowserWindow, app }) => {
      const rogue = new BrowserWindow({ show: false, webPreferences: {
        preload: app.getAppPath() + '/dist/preload.cjs', sandbox: true, contextIsolation: true, nodeIntegration: false } });
      try {
        await rogue.loadURL('data:text/html,<html><body>Untrusted document</body></html>');
        return await rogue.webContents.executeJavaScript('window.nfldb.state().then(() => "accepted", () => "blocked")');
      } finally { rogue.destroy(); }
    });
    expect(rejected).toBe('blocked');
    expect(errors).toEqual([]);
  } finally {
    await application.close();
    const within = relative(tmpdir(), directory);
    if (!within.startsWith('nfldb-electron-test-') || isAbsolute(within) || within.startsWith('..')) throw new Error('Unexpected test directory');
    await rm(directory, { recursive: true, force: true });
  }
});
