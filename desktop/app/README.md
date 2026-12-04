# NFLDB desktop

Electron packages the [existing React interface](../../frontend/README.md).
Scores, standings, leaders, splits, game, team and player pages use the hosted
NFLDB API and require an internet connection. Browsing does not require sign-in.

**Account** manages a ChatGPT connection and lists available models. There is no
desktop assistant or model inference. Electron owns sign-in and encrypted storage;
credentials stay outside React. The bundled Python runtime is a synthetic
analytics fixture, not an offline copy of the NFL database.

## Run

Requires Node.js 24.14 or later within version 24, npm 11, and a verified runtime
bundle for the same OS and architecture. Build the bundle using the
[runtime instructions](../runtime/README.md).

Install the shared frontend dependencies, then start Electron. From this
directory, in PowerShell:

```powershell
npm --prefix ../../frontend ci --legacy-peer-deps
npm ci
$env:NFLDB_DESKTOP_RUNTIME = (Resolve-Path ../runtime/dist/nfldb-runtime-check).Path
npm start
```

Open **Account → Continue with ChatGPT** and review the permissions in your browser.
Only a verified connection with ChatGPT plan permission can load its model list.
**Manage ChatGPT usage** opens ChatGPT's access and usage settings.

Credentials are encrypted with Electron's asynchronous `safeStorage` API under
the OS application-data directory, in `NFLDB Desktop/credentials.enc`. Sign-out
attempts remote revocation and clears the local tokens. If revocation cannot be
confirmed, the app explains how to disconnect it in ChatGPT settings.

## Check and package

With the runtime variable set:

```powershell
npm test
npm run test:desktop
npm run package
```

Unit tests cover account storage, sign-in and the read-only API adapter. The desktop
test exercises the shared pages, search, reloads and account bridge with controlled
HTTP responses and an isolated account store. It also checks the real bundled
fixture query. Tests use no ChatGPT account or model requests.

`npm run build` builds the shared frontend in desktop mode. Hash-based routes
keep navigation inside the bundled document; `/api` requests go through an
allowlisted GET-only adapter to `https://nfl-db.cloud.run`. External scripts and
direct model requests from React are blocked.

Package on the target OS and architecture. Forge embeds the complete runtime
folder. Windows output is `out/NFLDB-win32-x64/NFLDB.exe`; keep that entire output
folder together. These builds are unsigned application folders, not installers.
