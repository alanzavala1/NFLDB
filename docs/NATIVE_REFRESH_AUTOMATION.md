# Scheduled data refresh

The **Prepare native data release** workflow builds new data separately from the
serving website. GitHub Actions runs it daily at 09:00 UTC and performs the full
audit on Thursdays. During the season, [Cloud Scheduler](../ops/README.md)
starts extra checks after the usual nflverse Sunday and prime-time batches.
Both schedules use the same GitHub workflow.

## Configuration

| Repository setting | Purpose |
|---|---|
| Variable `NATIVE_REFRESH_POINTER` | Existing cloud selection URI; required for scheduled runs |
| Variable `NATIVE_REFRESH_TARGET` | `preview` or `production` to deploy a successful selection |
| Secrets `GCP_PROJECT_ID`, `GCP_WIF_PROVIDER`, `GCP_SA_EMAIL` | Google Cloud authentication through GitHub OIDC |

Manual runs accept a `pointer` override, optional `season`, `force` flag and
`mode`. Without a season, planning uses the newest scheduled year. The native
path requires that season's three RDS assets and cannot refresh schedules alone.

| Mode | Behavior |
| --- | --- |
| `routine` | Runs daily except Thursday. Skips unchanged sources unless forced. Replays checks for the refreshed season and reuses previous passing and receiving results only when the season's inputs, stored rows and validation environment match. |
| `audit` | Runs Thursday or on demand, even if watched sources are unchanged. Replays passing and receiving checks for every season against the captured inputs. |
| `rebuild` | Runs on demand. Rebuilds analytics for all seasons from the captured inputs and replays all checks. |

Every prepared release runs the database-wide and API checks. Audit and rebuild
refresh the requested season and use saved captures for the rest of history.

The extra game-day checks start a single release for the latest available batch
once play-by-play, weekly player stats and detailed play credits have all changed
since the selected release. Final scores can appear on the live scoreboard before
those files finish publishing. Daily runs also pick up individual source changes.
The manual `after_games` input applies the same batch check in routine mode.

The worker uses Ubuntu 24.04, Python 3.12, uv 0.11.23 and R 4.6.1. Python and R
locks are verified even when dependency caches are restored. Cloud permissions
must allow release creation and conditional selection updates; see
[deployment setup](../DEPLOY.md#cloud-setup).

## Run sequence

1. Read the selected publication and compare its watermarks with three native
   RDS feeds and nine watched vendor feeds. No large data download is needed yet.
2. If preparation is required, download the pinned database and restore
   the historical input collections.
3. Capture the refreshed season, calculate passing exports, and combine them with
   unchanged history. The capture keeps its FTN charting download, and preparation
   stores that file, so FTN published mid-run waits for the next refresh. For a
   supplemental-only routine update, reuse the current season's captures if all
   three core file versions still match and FTN has not changed. Passing composition checks
   [file integrity and source bindings](PASSING_RELEASE_VALIDATION.md#export-and-validate).
4. Prepare a candidate, validate it during release packaging and pack matching captures.
5. Publish to a new immutable prefix and conditionally select it using the pointer
   generation observed before preparation.
6. If configured, invoke **Deploy native snapshot** with that exact selection.

Refresh jobs share one queue. A concurrent external selection change still causes
the conditional update to fail. Failed preparation does not publish or acknowledge
new source versions. Failed deployment retains the completed publication for retry.

## Local operation

From `api/`, using an authenticated Google Cloud CLI and the
[locked R environment](../api/r/README.md):

```sh
uv run --locked python -m jobs.refresh_native plan \
  --pointer gs://BUCKET/native/candidates/current.json \
  --season 2026 --output data/plan.json
```

When `changed` is true, [download](CLOUD_RELEASES.md#download-a-selected-release)
with `--include-captures` and the plan's `selection.pointer_generation` and
`selection.pointer_sha256`. Then:

```sh
uv run --locked python -m jobs.refresh_native prepare \
  --plan data/plan.json --download data/selected-download \
  --workspace data/new-refresh --rscript PATH_TO_RSCRIPT \
  --r-library PATH_TO_LOCKED_LIBRARY
```

Use new output paths. `refresh.json` marks completed preparation; publication and
selection remain explicit [cloud release commands](CLOUD_RELEASES.md).

## Diagnosis and recovery

Workflow artifacts retain plans, logs, validation reports and publication/selection
receipts. The run summary shows how many seasons received fresh checks or reused
passing and receiving validation. Large databases and captures remain in Cloud Storage. `[refresh-timing]`
records in `preparation.log` report stage duration and failure status; nested
stage times overlap and must not be summed.

Optional failed or mid-build changed sources retain their old watermarks for a
later retry. A completed but unselected release can be inspected or selected
explicitly. Retry a failed deployment with its saved selection identity rather
than rerunning calculation. See [rollout and rollback](../DEPLOY.md).
