# Postgame scheduler

Cloud Scheduler calls [postgame-dispatch.yaml](postgame-dispatch.yaml) in Google
Workflows. It starts [the GitHub refresh](../.github/workflows/refresh-native.yml)
in routine mode with `after_games` enabled. The refresh checks the selected release
and builds only when all three core source versions have advanced.
[postgame-schedules.json](postgame-schedules.json) defines the polling windows in UTC.

## Setup

Enable Cloud Scheduler, Workflows, Workflow Executions and Secret Manager in
the target Google Cloud project. In the same project, create:

- `nfldb-postgame-clock` service account with `roles/workflows.invoker`.
- `nfldb-postgame-runner` service account with `roles/secretmanager.secretAccessor`
  on the `nfldb-postgame-dispatch-token` secret only.
- A version of that secret containing a fine-grained GitHub token scoped to
  `alanzavala1/NFLDB` with **Actions: Read and write**.

Deploy the dispatcher with the runner identity. The workflow reads a credential,
so keep call logging off and execution history at the basic level.

```powershell
$project = 'YOUR_PROJECT_ID'
gcloud workflows deploy nfldb-postgame-dispatch --project=$project --location=us-central1 --source=ops/postgame-dispatch.yaml --service-account="nfldb-postgame-runner@$project.iam.gserviceaccount.com" --call-log-level=log-none --execution-history-level=execution-history-basic
```

Run the dispatcher once and verify that it returns the GitHub run URL. This can
publish a release if there is a new batch. Wait for any active refresh to finish
before running the check.

```powershell
gcloud workflows run nfldb-postgame-dispatch --project=$project --location=us-central1
.\ops\enable-postgame-scheduler.ps1 -Project $project
```

## Verify and recover

Match the Cloud Scheduler execution to the GitHub run returned by Workflows.
Check the GitHub run for a no-change result or a successful publish and deployment.
If dispatch authentication fails, add a replacement token as a new secret version.
Pause either named Cloud Scheduler job to stop that schedule.
