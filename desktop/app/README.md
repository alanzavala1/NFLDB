# Desktop connection check

An Electron window for connecting a ChatGPT account, listing its available models
and querying a bundled Python analytics fixture. It makes no AI inference requests.

Electron owns browser sign-in and encrypted account storage. The React page uses
a restricted bridge; credentials stay in the main process. The local data check
runs the packaged Wren/DuckDB executable against synthetic receiving data.

## Run

Requires Node.js 24.14 or later within version 24, npm 11, and a verified runtime
bundle for the same OS and architecture. Build the bundle using the
[runtime instructions](../runtime/README.md).

From this directory, in PowerShell:

```powershell
npm ci
$env:NFLDB_DESKTOP_RUNTIME = (Resolve-Path ../runtime/dist/nfldb-runtime-check).Path
npm start
```

Choose **Continue with ChatGPT** and review the permissions in your system browser.
Only a verified connection with ChatGPT plan permission can load its model list.
**Manage usage** opens ChatGPT's access and usage settings.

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

Unit tests use a simulated OAuth server and signed fixture tokens. The desktop
test launches Electron with an isolated account store and runs the real bundled
query. Neither test uses a ChatGPT account or makes model requests.

Package on the target OS and architecture. Forge embeds the complete runtime
folder. Windows output is `out/NFLDB-win32-x64/NFLDB.exe`; keep that entire output
folder together. These builds are unsigned application folders, not installers.
