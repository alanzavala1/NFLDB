import { _electron as electron, expect, test } from '@playwright/test';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { isAbsolute, join, relative } from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

test('isolated desktop launches, queries its packaged runtime and rejects another document', async ({}, info) => {
  const directory = await mkdtemp(join(tmpdir(), 'nfldb-electron-test-'));
  const runtime = process.env.NFLDB_DESKTOP_RUNTIME;
  if (!runtime) throw new Error('Set NFLDB_DESKTOP_RUNTIME to a verified bundle folder.');
  const application = await electron.launch({ executablePath: require('electron'), args: [process.cwd()],
    env: { ...process.env, NFLDB_DESKTOP_DATA_DIR: directory, NFLDB_DESKTOP_HIDE_WINDOW: '1' } });
  try {
    const page = await application.firstWindow();
    await expect(page.getByRole('button', { name: 'Continue with ChatGPT' })).toBeVisible();
    await expect(page.getByText('Not connected', { exact: true })).toBeVisible();
    const surface = await page.evaluate(() => ({
      bridge: Object.keys(window.nfldb),
      require: typeof (window as unknown as { require?: unknown }).require,
      process: typeof (window as unknown as { process?: unknown }).process,
    }));
    expect(surface.require).toBe('undefined'); expect(surface.process).toBe('undefined');
    expect(surface.bridge).not.toContain('invoke'); expect(surface.bridge).not.toContain('accessToken');
    const denied = await page.evaluate(() => window.nfldb.research({ model: 'unavailable', question: 'fixture question' }));
    expect(denied.ok).toBe(false);
    if (!denied.ok) expect(denied.error.code).toBe('plan_not_enabled');
    const disk = await readFile(join(directory, 'credentials.enc'));
    expect(disk.toString('utf8')).not.toContain('hostId');
    expect(disk.toString('utf8')).not.toContain('urn:uuid:');
    const networkBlocked = await page.evaluate(async () => {
      try { await fetch('https://api.openai.com/v1/models'); return false; } catch { return true; }
    });
    expect(networkBlocked).toBe(true);
    await page.getByRole('button', { name: 'Run local data check' }).click();
    await expect(page.getByRole('cell', { name: '20%', exact: true })).toBeVisible({ timeout: 60_000 });
    await expect(page.getByRole('cell', { name: '75%', exact: true })).toBeVisible();
    await expect(page.getByText('Passed', { exact: true })).toBeVisible();
    await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].showInactive());
    await page.screenshot({ path: info.outputPath('connection-check.png'), fullPage: true });
    const rejected = await application.evaluate(async ({ BrowserWindow, app }) => {
      const rogue = new BrowserWindow({ show: false, webPreferences: {
        preload: app.getAppPath() + '/dist/preload.cjs', sandbox: true, contextIsolation: true, nodeIntegration: false,
      } });
      try {
        await rogue.loadURL('data:text/html,<html><body>Untrusted document</body></html>');
        return await rogue.webContents.executeJavaScript('window.nfldb.state().then(() => "accepted", () => "blocked")');
      } finally { rogue.destroy(); }
    });
    expect(rejected).toBe('blocked');
    await page.getByRole('button', { name: 'Run local data check' }).click();
    await expect(page.getByRole('button', { name: 'Run local data check' })).toBeEnabled();
  } finally {
    await application.close();
    const within = relative(tmpdir(), directory);
    if (!within.startsWith('nfldb-electron-test-') || isAbsolute(within) || within.startsWith('..')) throw new Error('Unexpected test directory');
    await rm(directory, { recursive: true, force: true });
  }
});
