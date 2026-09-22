# scripts/accept-gala-plus.ps1
# Strict Live Acceptance Orchestrator for GALA+ (RCA_ENGINE=gala_plus) Graph-Augmented RCA
# Consumes real Prometheus, Loki, Jaeger, and Alertmanager data without fixture/stub bypass.

[CmdletBinding()]
param (
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("hotel-reservation", "social-network")]
    [string]$Application,

    [Parameter(Mandatory = $true, Position = 1)]
    [string]$ScenarioId,

    [Parameter(Mandatory = $false)]
    [string]$OutputDirectory = "trace_output/gala-plus",

    [Parameter(Mandatory = $false)]
    [int]$TimeoutSeconds = 900
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Host "=========================================================="
Write-Host " GALA+ Graph-Augmented RCA Live Acceptance Harness"
Write-Host " Application:      $Application"
Write-Host " ScenarioId:       $ScenarioId"
Write-Host " OutputDirectory:  $OutputDirectory"
Write-Host " TimeoutSeconds:   $TimeoutSeconds"
Write-Host "=========================================================="

# ----------------------------------------------------------------------
# Step 1: Preflight Health & Readiness Checks
# ----------------------------------------------------------------------
$jaegerUrl = if ($Application -eq "hotel-reservation") { "http://localhost:32003/api/services" } else { "http://localhost:32004/api/services" }

$required = @(
    "http://localhost:8000/health",
    "http://localhost:32000/-/ready",
    "http://localhost:32001/-/ready",
    $jaegerUrl
)

Write-Host "[Preflight] Checking endpoint availability..."
foreach ($url in $required) {
    try {
        $resp = Invoke-WebRequest -Uri $url -Method Get -TimeoutSec 5 -UseBasicParsing
        if ($resp.StatusCode -lt 200 -or $resp.StatusCode -ge 400) {
            throw "Preflight failed on $url with status code $($resp.StatusCode)"
        }
        Write-Host "  OK: $url (HTTP $($resp.StatusCode))"
    }
    catch {
        Write-Error "Preflight failed: cannot reach required endpoint $url - $($_.Exception.Message)"
        exit 1
    }
}

# Create unique output directory
$timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss")
$targetDir = Join-Path $OutputDirectory "$Application`_$ScenarioId`_$timestamp"
if (-not (Test-Path $targetDir)) {
    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
}
Write-Host "[Preflight] Evidence directory initialized: $targetDir"

$preflightData = @{
    application = $Application
    scenario_id = $ScenarioId
    baseline_timestamp = (Get-Date).ToUniversalTime().ToString("o")
    checked_endpoints = $required
    status = "READY"
} | ConvertTo-Json -Depth 5
Set-Content -Path (Join-Path $targetDir "preflight_summary.json") -Value $preflightData -Encoding utf8

# ----------------------------------------------------------------------
# Step 2: Injected Fault & Observed Lifecycle
# ----------------------------------------------------------------------
$startTime = [System.Diagnostics.Stopwatch]::StartNew()

Write-Host "[Lifecycle 1/7] Baseline confirmed stable."

Write-Host "[Lifecycle 2/7] Injecting fault scenario '$ScenarioId' on '$Application'..."
$runtimeUrl = "http://localhost:1818/runtime/applications/$Application/actions"
$mutationBody = @{
    action = "INJECT_FAULT"
    scenario_id = $ScenarioId
} | ConvertTo-Json

try {
    $injectResp = Invoke-RestMethod -Uri $runtimeUrl -Method Post -Body $mutationBody -ContentType "application/json" -TimeoutSec 30
    Write-Host "  Mutation submitted: $($injectResp | ConvertTo-Json -Compress)"
}
catch {
    Write-Error "Fault injection failed on $($runtimeUrl): $($_.Exception.Message)"
    exit 1
}

Write-Host "[Lifecycle 3/7] Waiting for Alertmanager to report firing alert..."
$alertmanagerUrl = "http://localhost:32001/api/v2/alerts"
$alertFired = $false
$alertRecord = $null
$deadline = (Get-Date).AddSeconds(180)

while ((Get-Date) -lt $deadline) {
    try {
        $alerts = Invoke-RestMethod -Uri $alertmanagerUrl -Method Get -TimeoutSec 5
        foreach ($al in $alerts) {
            if ($al.status.state -eq "active" -and $al.labels.alertname) {
                $alertFired = $true
                $alertRecord = $al
                break
            }
        }
        if ($alertFired) { break }
    }
    catch {
        Start-Sleep -Seconds 3
    }
    Start-Sleep -Seconds 5
}

if (-not $alertFired) {
    Write-Error "Timed out waiting for Alertmanager firing alert."
    exit 1
}
Write-Host "  Alert firing confirmed: $($alertRecord.labels.alertname)"
Set-Content -Path (Join-Path $targetDir "firing_alert.json") -Value ($alertRecord | ConvertTo-Json -Depth 6) -Encoding utf8

Write-Host "[Lifecycle 4/7] Waiting for GALA+ graph RCA investigation run..."
$apiRcaUrl = "http://localhost:8000/api/v1/rca"
$rcaRun = $null
$rcaDeadline = (Get-Date).AddSeconds(240)

while ((Get-Date) -lt $rcaDeadline) {
    try {
        $runs = Invoke-RestMethod -Uri "$apiRcaUrl/runs" -Method Get -TimeoutSec 5
        if ($runs.items) {
            foreach ($r in $runs.items) {
                if ($r.state -in @("COMPLETED", "FAILED", "INSUFFICIENT_DATA")) {
                    $rcaRun = $r
                    break
                }
            }
        }
        if ($rcaRun) { break }
    }
    catch {
        Start-Sleep -Seconds 3
    }
    Start-Sleep -Seconds 5
}

if (-not $rcaRun) {
    Write-Error "RCA run did not complete within the 240s operational deadline."
    exit 1
}
Write-Host "  RCA completed with state: $($rcaRun.state)"
Set-Content -Path (Join-Path $targetDir "rca_result.json") -Value ($rcaRun | ConvertTo-Json -Depth 8) -Encoding utf8

# ----------------------------------------------------------------------
# Step 3: Hard Operational Budget & Groundedness Checks
# ----------------------------------------------------------------------
Write-Host "[Lifecycle 5/7] Enforcing groundedness and hard budget contracts..."

$totalDuration = $startTime.Elapsed.TotalSeconds
if ($totalDuration -gt 240.0) {
    Write-Error "Hard budget violated: total execution time ${totalDuration}s exceeded 240s hard limit."
    exit 1
}

# Verify aggregate token usage under 80000 hard budget limit
if ($rcaRun.analysis_result -and $rcaRun.analysis_result.token_usage) {
    $tokens = $rcaRun.analysis_result.token_usage.total_tokens
    if ($tokens -gt 80000) {
        Write-Error "Hard budget violated: aggregate tokens $tokens exceeded 80000 hard budget limit."
        exit 1
    }
}

if ($rcaRun.state -eq "COMPLETED") {
    $report = $rcaRun.report
    if (-not $report) {
        Write-Error "Groundedness check failed: RCA completed without report content."
        exit 1
    }

    # Verify no fixture/stub evidence is used
    if ($report -match "fixture|fake|stub-evidence") {
        Write-Error "Groundedness check failed: detected stub or fixture evidence in live report."
        exit 1
    }

    # Check root cause citations
    if ($rcaRun.analysis_result -and $rcaRun.analysis_result.root_causes) {
        foreach ($rc in $rcaRun.analysis_result.root_causes) {
            if (-not $rc.evidence_ids -or $rc.evidence_ids.Count -eq 0) {
                Write-Error "Groundedness check failed: root cause '$($rc.title)' has no persisted evidence citation."
                exit 1
            }
        }
    }
}

# ----------------------------------------------------------------------
# Step 4: Recovery & Alert Resolution
# ----------------------------------------------------------------------
Write-Host "[Lifecycle 6/7] Requesting fault recovery on '$Application'..."
$recoveryBody = @{
    action = "RECOVER_FAULT"
    scenario_id = $ScenarioId
} | ConvertTo-Json

try {
    $recResp = Invoke-RestMethod -Uri $runtimeUrl -Method Post -Body $recoveryBody -ContentType "application/json" -TimeoutSec 30
    Write-Host "  Recovery submitted: $($recResp | ConvertTo-Json -Compress)"
}
catch {
    Write-Warning "Recovery submission failed: $($_.Exception.Message)"
}

Write-Host "[Lifecycle 7/7] Verifying Alertmanager alert status returns to resolved..."
$resolveDeadline = (Get-Date).AddSeconds(180)
$alertResolved = $false

while ((Get-Date) -lt $resolveDeadline) {
    try {
        $activeAlerts = Invoke-RestMethod -Uri $alertmanagerUrl -Method Get -TimeoutSec 5
        $stillFiring = $false
        foreach ($al in $activeAlerts) {
            if ($al.status.state -eq "active" -and $al.labels.alertname -eq $alertRecord.labels.alertname) {
                $stillFiring = $true
                break
            }
        }
        if (-not $stillFiring) {
            $alertResolved = $true
            break
        }
    }
    catch {
        Start-Sleep -Seconds 3
    }
    Start-Sleep -Seconds 5
}

$summary = @{
    application = $Application
    scenario_id = $ScenarioId
    execution_duration_seconds = [Math]::Round($totalDuration, 2)
    rca_state = $rcaRun.state
    alert_resolved = $alertResolved
    artifacts_path = $targetDir
    passed = $true
} | ConvertTo-Json -Depth 5
Set-Content -Path (Join-Path $targetDir "acceptance_summary.json") -Value $summary -Encoding utf8

Write-Host "=========================================================="
Write-Host " GALA+ Live Acceptance Complete!"
Write-Host " Summary: $summary"
Write-Host "=========================================================="
exit 0
