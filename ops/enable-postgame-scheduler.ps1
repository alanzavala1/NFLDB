# Run after verifying the deployed dispatcher can start a GitHub run.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Project,
    [string]$Location = 'us-central1'
)

$ErrorActionPreference = 'Stop'
$config = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'postgame-schedules.json') | ConvertFrom-Json
$workflow = 'nfldb-postgame-dispatch'
$clock = "nfldb-postgame-clock@$Project.iam.gserviceaccount.com"
$target = "https://workflowexecutions.googleapis.com/v1/projects/$Project/locations/$Location/workflows/$workflow/executions"

$versions = gcloud secrets versions list nfldb-postgame-dispatch-token "--project=$Project" --filter=state=ENABLED --format='value(name)' --limit=1
if ($LASTEXITCODE -ne 0 -or -not $versions) { throw 'The GitHub dispatch secret needs an enabled version.' }
$state = gcloud workflows describe $workflow "--project=$Project" "--location=$Location" --format='value(state)'
if ($LASTEXITCODE -ne 0 -or $state -ne 'ACTIVE') { throw 'The Google Workflows dispatcher must be active.' }

$json = gcloud scheduler jobs list "--project=$Project" "--location=$Location" --format=json
if ($LASTEXITCODE -ne 0) { throw 'Could not check existing scheduler jobs.' }
$existing = $json | ConvertFrom-Json
foreach ($slot in $config.jobs.PSObject.Properties) {
    $job = $existing | Where-Object { $_.name.EndsWith("/jobs/$($slot.Name)") }
    if ($job) {
        if ($job.schedule -ne $slot.Value -or $job.timeZone -ne $config.timeZone -or
            $job.httpTarget.uri -ne $target -or $job.httpTarget.oauthToken.serviceAccountEmail -ne $clock -or
            $job.httpTarget.httpMethod -ne 'POST' -or $job.state -ne 'ENABLED') {
            throw "Existing job $($slot.Name) needs review before it can be reused."
        }
        Write-Output "$($slot.Name) already enabled."
        continue
    }

    $options = @(
        "--project=$Project", "--location=$Location", "--schedule=$($slot.Value)"
        "--time-zone=$($config.timeZone)", "--uri=$target", '--http-method=POST'
        "--oauth-service-account-email=$clock", '--headers=Content-Type=application/json'
        '--message-body={}', '--max-retry-attempts=0', '--quiet'
    )
    gcloud scheduler jobs create http $slot.Name @options
    if ($LASTEXITCODE -ne 0) { throw "Could not enable $($slot.Name)." }
}
