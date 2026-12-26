# Desktop Python runtime

Requires Python 3.12 and uv 0.11.23. Run these commands from `desktop/runtime`
on the target operating system and architecture.

## Build the offline statistics worker

The desktop app uses DuckDB and the API's data services to query the installed
NFLDB release.

```sh
uv run --locked --group build pyinstaller standings.spec --clean --noconfirm
```

Keep the complete `dist/nfldb-standings` folder in place. Electron uses it
during development and Forge copies it into the app. The
[desktop workflow](../../.github/workflows/desktop-app.yml) runs the
[offline test](../app/README.md#check-and-package) against the packaged Windows app.

## Run the developer diagnostic

The optional `diagnostic` group adds Wren to test analytics queries against
a synthetic DuckDB fixture. The diagnostic runs independently of Electron.

```sh
uv run --locked --group diagnostic python runtime_check.py
uv run --locked --group diagnostic pyinstaller runtime.spec --clean --noconfirm
uv run --locked --group diagnostic python verify_bundle.py dist/nfldb-runtime-check
```

The fixture verifier copies its bundle into a path containing spaces and Unicode, clears
PATH, invalidates Python development paths and runs from a separate working
directory. It checks aggregate results, bundled dependency locations, unchanged
fixture bytes and the expected invalid-query exit. Each process must finish
within 60 seconds. Successful verification prints a JSON report including size
and dependency versions.

`runtime.spec` explicitly includes Wren's dynamically loaded DuckDB connector,
SQL dialect modules, package metadata and the SQL fixture. Dependencies use a
separate `uv.lock`; building this executable does not change the API environment.

The [runtime workflow](../../.github/workflows/desktop-runtime.yml) checks the
analytics fixture on Windows x64, macOS arm64 and macOS x64. It attaches a
verified diagnostic archive for each platform. Extract the complete folder
before running the executable.
