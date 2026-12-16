# NFLDB desktop

Electron packages the [existing React interface](../../frontend/README.md).
Scores, Standings, Gamebook, Teams, Player Profiles, Leaders, Splits and search
read from a local NFLDB release. Browsing does not require sign-in.

**Account** manages a ChatGPT connection and lists available models. There is no
desktop assistant or model inference. Electron owns sign-in and encrypted storage.

## Run

Requires Node.js 24.14 or later within version 24, npm 11, and Python runtime
bundles for the same OS and architecture. Build them using the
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

## Use NFLDB offline on Windows

[Download a selected release](../../docs/CLOUD_RELEASES.md#download-a-selected-release)
or use a [verified local release](../../docs/OFFLINE_RELEASES.md). Close NFLDB
and place the complete pipeline release in `%APPDATA%\NFLDB Desktop\release`.
Keep `nfl.duckdb` and its matching `release.json` together at that level.
For an unpackaged app started with `NFLDB_DESKTOP_DATA_DIR`, use the `release`
folder under that directory. To try a separate profile with either build, launch
with `--user-data-dir=C:\path\to\profile` and put the release under that profile.

Start NFLDB and open **Scores**. On the first request, the bundled Python process
checks the database size and SHA-256 against the release manifest, then serves
queries with that read-only DuckDB connection.
If verification fails, close the app and replace the release folder with a
complete verified copy.
**Results through** is the date of the latest completed regular-season or playoff
game in the selected season that appears in the snapshot. **Prepared** is the
pipeline build date in UTC.
Scores labels results received from the live feed. When disconnected, it displays
the saved schedule and results. Gamebook shows box scores, plays, lineups,
ratings and player charts from the installed snapshot. Available sections can be
opened even when other sections are missing. To open a game missing from the
snapshot, install a release that contains it.
Team pages use the saved schedule, roster, analytics and situational splits.
Injury reports show the latest saved week for the selected season. Depth charts
show the saved vendor snapshot for its own season.
Player profiles, career comparisons, splits and league rankings use the data
available in the same release. An unverified split keeps its coverage note.
When remote artwork cannot load, the app shows team abbreviations and player
placeholders. Live scores, highlight videos and ChatGPT sign-in require internet
access.

## Check and package

With the runtime variable set:

```powershell
npm test
npm run test:desktop
npm run package
```

Unit tests cover account storage, sign-in and the live scoreboard adapter. The
desktop tests exercise the shared statistics views and search offline, check
release verification and run the bundled analytics fixture. Tests use no ChatGPT
account or model requests.

To rerun the offline test against the packaged Windows app, run this after packaging:

```powershell
$env:NFLDB_DESKTOP_TEST_EXECUTABLE = (Resolve-Path ./out/NFLDB-win32-x64/NFLDB.exe).Path
npm exec -- playwright test standings.spec.ts
```

`npm run build` builds the shared frontend in desktop mode. Hash-based routes
keep navigation inside the bundled document. Electron sends the shared statistic
requests to a private Python subprocess. Only the live scoreboard uses the
GET-only adapter to `https://nfl-db.cloud.run`.

Package on the target OS and architecture. Forge embeds the runtime folders.
Windows output is `out/NFLDB-win32-x64/NFLDB.exe`. Keep the entire unsigned
application folder together and install the release separately in the app data folder.
