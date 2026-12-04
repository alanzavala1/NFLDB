# Desktop connection check

An Electron diagnostic app for connecting a ChatGPT account, listing available
models and checking a packaged Python analytics runtime with synthetic data.

Electron owns browser sign-in and encrypted account storage. The React page uses
a restricted bridge; credentials stay in the main process. The local data check
runs the packaged Wren/DuckDB executable against synthetic receiving data. A
separate subscription test exercises Python's LangGraph model/tool loop and a
follow-up through the same bridge. It has no chat interface or production NFL data.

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

## Test a subscription request

This test consumes the connected account's ChatGPT plan allowance. Connect in
NFLDB first, confirm plan access and keep paid extra usage disabled in ChatGPT
settings. Close NFLDB, then run:

```powershell
$env:NFLDB_RUN_SUBSCRIPTION_TEST = '1'
$env:NFLDB_PACKAGED_APP = (Resolve-Path out/NFLDB-win32-x64/NFLDB.exe).Path
npm run test:subscription
```

The test asks for a fixture catch rate, verifies the executed query's evidence
and asks a follow-up about receiving yards. Results go to
`test-results/subscription-proof.json`. There is no API-key fallback or automatic
retry. Ordinary tests and CI do not run this command.

Electron passes short-lived access tokens to its Python child through a private
pipe. The renderer receives answers and query evidence. Conversations stay in
Python memory and expire when the worker stops or the account changes. Each turn
allows at most three model calls and two tool calls within a 90-second deadline.
