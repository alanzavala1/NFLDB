# Local data releases

A release bundles a validated database, source watermarks and their manifests.
Building or selecting a local release does not upload data or deploy the website.
For the complete automated flow, use [refresh automation](NATIVE_REFRESH_AUTOMATION.md).

Run commands from `api/`. Examples use Bash line continuations. The source database
must be closed with no pending WAL; output paths must be new and their parents
must exist. Core and passing collections must cover every stored season required
by validation.

## Prepare and bundle

```sh
uv run --locked python -m jobs.refresh prepare watermarks.json \
  --source data/source.duckdb --candidate data/candidate.duckdb \
  --release data/new-release --seasons 2026 \
  --core-inputs data/core-inputs --passing-inputs data/passing-inputs
```

Preparation copies the source into a separate writable candidate, refreshes the
requested sources and rebuilds changed seasonal analytics plus global ratings
and career comparisons. Historical calculator exports and verified unchanged
seasonal outputs are reused; databases without reuse records rebuild all seasons.
Compaction rebuilds the closed candidate,
retaining the existing file if rebuilding fails or does not reduce its size.
Failures produce a warning; compaction needs space for a temporary second database.
Release packaging checks the candidate against its sources, database rules and
API responses. [Scheduled refreshes](NATIVE_REFRESH_AUTOMATION.md#configuration)
can reuse previously verified seasonal source checks.
The standalone `python -m jobs.prepare` command performs full validation by default.
Its `--incremental-analytics` option enables the same seasonal reuse with native
core and passing inputs; `--rebuild-all-analytics` forces every stored REG season
to rebuild. These options cannot be combined. Advanced vendor data retains its
existing whole-catalog refresh scope in incremental mode.

To bundle an already prepared database:

```sh
uv run --locked python -m jobs.release build \
  --database data/candidate.duckdb --output data/new-release \
  --core-inputs data/core-inputs --passing-inputs data/passing-inputs \
  --watermarks watermarks.json
```

The bundle contains `nfl.duckdb`, `validation.json`, `watermarks.json` and
`release.json`. The completion manifest is written last and binds file sizes,
hashes and validation-policy identity. Omitting `--watermarks` creates an empty
acknowledgment map; packaging alone does not establish source freshness.
Updated readers can load older releases; older readers reject the new preparation
format. [Deploy code and data together](../DEPLOY.md#deploy-a-release).

## Verify and select

```sh
uv run --locked python -m jobs.release verify --release data/new-release
uv run --locked python -m jobs.release select-local \
  --release data/new-release --pointer data/current.json
```

Initial selection requires an absent pointer. To update it, pass
`--expected-pointer-sha256` with the hash previously read. An exclusive writer
reservation and atomic replacement prevent stale updates. Keep the pointer
outside release directories. After a crash, confirm the publisher has stopped
before removing a stale lock file.

Database and watermarks are selected together. The operation does not replace
an open serving file or change `NFL_DB_PATH`.

## Source acknowledgments

A watermark records a consumed upstream version. Refresh observes versions before
and after preparation and advances only stable, successfully loaded inputs or
supported empty optional feeds. Failed, missing or changed sources retain their
old marks. RDS keys require matching [native source proof](UPSTREAM_PROVENANCE.md).

Release verification checks file integrity and compatibility with the current
validation policy. Statistical validation describes captured inputs, not future
upstream changes. See [cloud publication](CLOUD_RELEASES.md) to upload and select
an immutable cloud release.
