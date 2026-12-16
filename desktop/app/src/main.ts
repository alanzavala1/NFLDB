import { app, BrowserWindow, ipcMain, net, protocol, safeStorage, shell, type IpcMainInvokeEvent } from 'electron';
import { mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { z } from 'zod';
import { Accounts } from './accounts.js';
import type { DesktopState } from './contracts.js';
import { DesktopError, publicError } from './errors.js';
import { runFixture } from './fixture.js';
import { LocalData } from './local-data.js';
import { APP_URL, CSP, rendererFile, trustedDocument } from './protocol.js';
import { Provider, USAGE_URL } from './provider.js';
import { SecureStore } from './secure-store.js';
import { externalLink, serveApi } from './hosted-api.js';

const directory = dirname(fileURLToPath(import.meta.url));
const renderer = join(directory, 'renderer');
app.setName('NFLDB');
app.setAppUserModelId('org.nfldb.desktop');
const developmentDataDirectory = app.isPackaged ? undefined : process.env.NFLDB_DESKTOP_DATA_DIR;
const dataDirectory = app.commandLine.getSwitchValue('user-data-dir')
  ? app.getPath('userData')
  : resolve(developmentDataDirectory || join(app.getPath('appData'), 'NFLDB Desktop'));
mkdirSync(dataDirectory, { recursive: true, mode: 0o700 });
app.setPath('userData', dataDirectory);
const localData = new LocalData(
  app.isPackaged ? join(process.resourcesPath, 'nfldb-standings') : join(app.getAppPath(), '../runtime/dist/nfldb-standings'),
  join(dataDirectory, 'release'),
);
protocol.registerSchemesAsPrivileged([{ scheme: 'nfldb', privileges: { standard: true, secure: true, supportFetchAPI: true } }]);

let window: BrowserWindow | undefined;
let accounts: Accounts;
const provider = new Provider();
let catalog: AbortController | undefined;
let fixture: AbortController | undefined;
let state: DesktopState = { accounts: [], activeId: null, accountBusy: false, models: [],
  modelStatus: 'idle', fixture: null, fixtureBusy: false, planAcknowledged: false };

function publish() { if (window && !window.isDestroyed()) window.webContents.send('nfldb:state-changed', state); }
function resetModels() { catalog?.abort(); catalog = undefined; state.models = []; state.modelStatus = 'idle'; }
async function accountView() { Object.assign(state, await accounts.view()); }

async function loadModels() {
  resetModels();
  const active = state.accounts.find(account => account.id === state.activeId);
  if (!active?.planEnabled || state.accountBusy) { publish(); return; }
  const controller = new AbortController(); catalog = controller;
  state.modelStatus = 'loading'; publish();
  try {
    const token = await accounts.accessToken(controller.signal);
    const models = await provider.models(token, controller.signal);
    if (catalog !== controller || controller.signal.aborted) return;
    state.models = models; state.modelStatus = 'ready';
  } catch (error) {
    if (catalog !== controller || controller.signal.aborted) return;
    state.modelStatus = 'error'; state.notice = publicError(error);
  } finally {
    if (catalog === controller) { catalog = undefined; await accountView(); publish(); }
  }
}

async function changeAccount(action: () => Promise<unknown>) {
  if (state.accountBusy) throw new DesktopError('account_busy', 'Finish or cancel the current account action first.');
  state.accountBusy = true; resetModels(); delete state.notice; publish();
  try { await action(); }
  finally { await accountView(); state.accountBusy = false; publish(); void loadModels(); }
}

function register(channel: string, action: (...args: unknown[]) => unknown) {
  ipcMain.handle(`nfldb:${channel}`, async (event: IpcMainInvokeEvent, ...args: unknown[]) => {
    if (!trustedDocument(event.senderFrame?.url || '', event.sender === window?.webContents,
      event.senderFrame === window?.webContents.mainFrame)) throw new Error('Untrusted desktop request');
    try { return await action(...args); }
    catch (error) { state.notice = publicError(error); publish(); return undefined; }
  });
}

function installIpc() {
  register('state', () => state);
  register('sign-in', add => {
    if (typeof add !== 'boolean') throw new DesktopError('invalid_input', 'Invalid sign-in request.');
    return changeAccount(() => accounts.signIn(add));
  });
  register('cancel-sign-in', () => accounts.cancel());
  register('select-account', id => {
    const parsed = z.uuid().safeParse(id);
    if (!parsed.success) throw new DesktopError('invalid_input', 'Choose a saved account.');
    return changeAccount(() => accounts.select(parsed.data));
  });
  register('sign-out', () => changeAccount(async () => { state.notice = await accounts.signOut(); }));
  register('acknowledge-plan', async () => { await accounts.acknowledge(); await accountView(); publish(); });
  register('refresh-models', loadModels);
  register('manage-usage', () => shell.openExternal(USAGE_URL));
  register('run-fixture', async () => {
    if (fixture) return;
    const controller = new AbortController(); fixture = controller;
    state.fixtureBusy = true; state.fixture = null; delete state.notice; publish();
    try {
      const bundle = app.isPackaged ? join(process.resourcesPath, 'nfldb-runtime-check')
        : resolve(process.env.NFLDB_DESKTOP_RUNTIME || join(app.getAppPath(), '../runtime/dist/nfldb-runtime-check'));
      state.fixture = await runFixture(bundle, controller.signal);
    } finally { fixture = undefined; state.fixtureBusy = false; publish(); }
  });
}

async function start() {
  const store = new SecureStore(dataDirectory, {
    available: () => safeStorage.isAsyncEncryptionAvailable(),
    encrypt: text => safeStorage.encryptStringAsync(text),
    decrypt: bytes => safeStorage.decryptStringAsync(bytes),
  });
  accounts = new Accounts(store, provider, async destination => {
    const url = new URL(destination);
    if (url.origin !== 'https://auth.openai.com' || url.pathname !== '/api/accounts/authorize') throw new Error('Unexpected sign-in destination');
    await shell.openExternal(url.href);
  });
  await accountView();
  protocol.handle('nfldb', async request => {
    const path = new URL(request.url).pathname;
    if (path === '/api/live/scoreboard') return serveApi(request, net.fetch);
    if (path.startsWith('/api/')) return localData.serve(request);
    const file = rendererFile(renderer, request.url, request.method);
    if (!file) return new Response('Not found', { status: 404 });
    try {
      const response = await net.fetch(pathToFileURL(file).href);
      const headers = new Headers(response.headers);
      headers.set('Content-Security-Policy', CSP);
      return new Response(response.body, { status: response.status, headers });
    } catch { return new Response('Not found', { status: 404 }); }
  });
  installIpc();
  window = new BrowserWindow({ width: 1360, height: 900, minWidth: 740, minHeight: 620,
    title: 'NFLDB', backgroundColor: '#0e0d15', show: false,
    webPreferences: { preload: join(directory, 'preload.cjs'), contextIsolation: true,
      sandbox: true, nodeIntegration: false, devTools: !app.isPackaged } });
  window.webContents.setWindowOpenHandler(({ url }) => {
    const destination = externalLink(url);
    if (destination) void shell.openExternal(destination);
    return { action: 'deny' };
  });
  window.webContents.on('will-navigate', (event, url) => {
    if (!trustedDocument(url, true, true)) event.preventDefault();
  });
  window.webContents.session.setPermissionRequestHandler((contents, permission, done, details) => {
    done(permission === 'clipboard-sanitized-write' && trustedDocument(details.requestingUrl, contents === window?.webContents, details.isMainFrame));
  });
  window.webContents.session.setPermissionCheckHandler((contents, permission, _origin, details) => {
    return permission === 'clipboard-sanitized-write' && trustedDocument(details.requestingUrl || '', contents === window?.webContents, details.isMainFrame);
  });
  window.webContents.session.on('will-download', event => event.preventDefault());
  window.setMenuBarVisibility(false);
  window.once('ready-to-show', () => {
    if (app.isPackaged || process.env.NFLDB_DESKTOP_HIDE_WINDOW !== '1') window?.show();
  });
  window.on('closed', () => { window = undefined; });
  await window.loadURL(APP_URL);
  void loadModels();
}

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => { window?.show(); window?.focus(); });
  app.whenReady().then(start).catch(() => {
    // Never log provider errors, callbacks or credentials.
    process.stderr.write('NFLDB desktop startup failed. Check secure storage and restart.\n'); app.exit(1);
  });
}
app.on('window-all-closed', () => app.quit());
app.on('before-quit', () => { accounts?.cancel(); catalog?.abort(); fixture?.abort(); localData.close(); });
