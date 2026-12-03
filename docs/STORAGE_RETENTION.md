# Storage retention

The retention workflow removes older container images and complete database
releases after a successful refresh. It defaults to a preview; deletion requires
an explicit workflow input or the `NATIVE_RETENTION_APPLY=true` repository variable.

## What stays

- Images used by live or tagged Cloud Run revisions, plus each service's recorded
  previous revision for rollback.
- Three recent image versions per package and three recent database releases.
- Images and releases less than seven days old, and images tagged `keep-*` or
  `retention-*`.
- Selected database releases and releases used by retained images. The immutable
  `nfldb.release.sha256` image label identifies the database bundle.

A retained release includes its database, validation report, watermarks and full
capture archive. Removing an older copy does not remove seasons from a kept
database. Unknown or incomplete bundles stay for manual review; non-Standard
storage also stays to avoid minimum-duration charges. Cleanup is limited to the
`nfldb` registry and `native/releases/` objects in the configured bucket.
The production selection must exist at `native/production/current.json`.

## Preview

Requires Python 3.12, the locked API dependencies, an authenticated Google Cloud
CLI and metadata read access. From `api/`:

```sh
uv run --locked python -m jobs.retention --project "$PROJECT_ID" --bucket "$BUCKET" \
  preview --output data/retention-plan.json
```

The output lists every retained/removable version, reasons, blockers and byte
counts. It reads object and image metadata; it does not download databases,
capture archives or image layers. Summed image sizes include shared layers and
are not an estimate of uniquely billable storage savings.

`Retain native releases` can also be dispatched with `operation=preview`. Its
artifact retains the plan for 14 days. With deletion disabled, successful refreshes
still produce previews automatically.

## Enable deletion

The workflow identity already needs registry read/write, Cloud Run read access
and bucket object access. Cleanup additionally requires bucket object deletion.
From the repository root, an administrator can grant the image permissions:

```sh
gcloud iam roles create nfldbArtifactRetention --project "$PROJECT_ID" \
  --file .github/iam/retention-artifacts-role.json
gcloud artifacts repositories add-iam-policy-binding nfldb --location us-central1 \
  --project "$PROJECT_ID" --member "serviceAccount:$GCP_SA_EMAIL" \
  --role "projects/$PROJECT_ID/roles/nfldbArtifactRetention"
```

The custom role adds only `artifactregistry.tags.delete` and
`artifactregistry.versions.delete`, bound to this repository. Inspect an existing
role before updating it if the role name already exists.

Review a preview with no blockers, then dispatch `operation=apply` for a one-time
cleanup. Set `NATIVE_RETENTION_APPLY=true` to apply the same policy automatically
after subsequent successful refreshes; unset it to return to previews.

Cleanup shares the refresh/publication lock and the deployment/rollback lock.
Both preview and production deployments use the same deployment queue. The apply
step rebuilds the metadata inventory and rejects changed references, modified
plans or plans older than six hours. It checks deletion permissions before
changing any objects. Each object deletion names one exact path
and requires its recorded generation. Images are deleted by immutable digest.

Image deletion is permanent. Bucket deletions follow the bucket's soft-delete
policy, so storage charges can continue until that recovery period ends. This
controls retained storage; it does not reduce refresh download charges or cap
the total cloud bill.

## Deployment records and recovery

After a verified deployment or rollback, the deploy workflow conditionally writes
`native/retention/<service>.json`. It records the live and previous revisions.
Cleanup stops if that record does not match current traffic or a referenced
image is missing. Unsupported services, regions or image manifest formats also
stop cleanup for review.

To initialize or repair a record, download the successful deployment's
`native-deployment-*` artifact and run from `api/`:

```sh
uv run --locked python -m jobs.retention --project "$PROJECT_ID" --bucket "$BUCKET" \
  record-deployment --evidence /path/to/native-deployment/result.json
```

The command checks current traffic and the immutable image digest before writing.
A record failure can leave a healthy deployment with cleanup blocked; repair the
record rather than deploying data again.

Partial cleanup failures stop further deletion. Inspect the retained plan and
workflow logs before retrying. An interrupted bundle deletion can leave an
incomplete directory for manual review; cleanup never recursively removes it.
