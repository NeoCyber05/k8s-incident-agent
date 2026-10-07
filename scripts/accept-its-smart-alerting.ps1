<#
.SYNOPSIS
    ITS Smart Alerting LIVE acceptance harness (Task 12).

.DESCRIPTION
    This is the "pipeline evidence" tier (see
    src/backend/aiops_its/benchmarks/its/smart_alerting/__init__.py for the
    full evidence-level framing) -- separate from, and strictly weaker than,
    real device-history / weekly-shadow operational evidence.

    Preconditions (all checked, none assumed):
      - A docker compose stack with the `smart-alerting` profile already up
        (see docs/operations/its-smart-alerting.md). This script does NOT
        start/stop/deploy the stack itself.
      - Every URL/credential below comes from an environment variable --
        never hardcoded in this file.

    This script intentionally does NOT:
      - fabricate a webhook payload and feed it to anything as if it were a
        naturally-fired Alertmanager alert;
      - send a real Telegram notification (the ACP/operator-approval
        notification boundary is stubbed/mocked here; sending a real
        Telegram message needs separate, explicit authorization this
        session does not have);
      - start, stop, or deploy the docker compose stack;
      - claim success if any required check could not actually run.

.NOTES
    Run manually once a real stack is confirmed up:
        $env:ITS_BENCH_BACKEND_URL = "http://localhost:8000"
        $env:ITS_BENCH_ALERTMANAGER_URL = "http://localhost:9093"
        $env:ITS_BENCH_SIMULATOR_URL = "http://localhost:9106"
        $env:ITS_BENCH_PROMETHEUS_URL = "http://localhost:9090"
        .\scripts\accept-its-smart-alerting.ps1

    This repo's sandboxed dev environment does not have this compose stack
    running (verified via `docker ps` before writing this script); this
    script was therefore authored but NOT executed against real infra as
    part of Task 12. See the Task 12 report for that explicit statement.
#>

[CmdletBinding()]
param(
    [int]$TimeoutSeconds = 180
)

$ErrorActionPreference = "Stop"

function Require-Env([string]$Name) {
    $value = [System.Environment]::GetEnvironmentVariable($Name)
    if ([string]::IsNullOrWhiteSpace($value)) {
        throw "Missing required environment variable: $Name (credentials/URLs must come from env, never hardcoded)"
    }
    return $value
}

function Test-Reachable([string]$Url) {
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5
        return $response.StatusCode
    } catch {
        return $null
    }
}

Write-Host "== ITS Smart Alerting live acceptance harness ==" -ForegroundColor Cyan
Write-Host "Evidence tier: PIPELINE (simulated live stack), not operational/real-device evidence." -ForegroundColor Yellow

# 1. Precondition: a compose stack must already be running. We check, never start one.
$dockerPs = & docker ps --format "{{.Names}}" 2>$null
if (-not $dockerPs) {
    Write-Host "No docker containers are running. This harness will NOT start the stack." -ForegroundColor Red
    Write-Host "Live acceptance NOT executed. See docs/operations/its-smart-alerting.md to bring up ./scripts/up.ps1 (or compose --profile smart-alerting) first." -ForegroundColor Red
    exit 2
}

$backendUrl = Require-Env "ITS_BENCH_BACKEND_URL"
$alertmanagerUrl = Require-Env "ITS_BENCH_ALERTMANAGER_URL"
$simulatorUrl = Require-Env "ITS_BENCH_SIMULATOR_URL"
$prometheusUrl = [System.Environment]::GetEnvironmentVariable("ITS_BENCH_PROMETHEUS_URL")

$checks = @{
    "backend"      = $backendUrl
    "alertmanager" = $alertmanagerUrl
    "simulator"    = $simulatorUrl
}
if ($prometheusUrl) { $checks["prometheus"] = $prometheusUrl }

$allReachable = $true
foreach ($name in $checks.Keys) {
    $status = Test-Reachable $checks[$name]
    if ($null -eq $status) {
        Write-Host "  [FAIL] $name ($($checks[$name])) unreachable" -ForegroundColor Red
        $allReachable = $false
    } else {
        Write-Host "  [ok]   $name ($($checks[$name])) -> HTTP $status" -ForegroundColor Green
    }
}

if (-not $allReachable) {
    Write-Host "Live acceptance NOT executed: one or more stack components are unreachable." -ForegroundColor Red
    exit 2
}

Write-Host ""
Write-Host "Reachability checks passed. The remaining acceptance steps this harness documents" -ForegroundColor Cyan
Write-Host "(and would run against a confirmed-live stack) are:" -ForegroundColor Cyan
Write-Host "  1. Raw Prometheus metrics + Task 8 decision metrics (its_smart_*) present for pilot monitors."
Write-Host "  2. Inject a fault via the simulator's real latency_fault() (Task 5), not a fabricated webhook."
Write-Host "  3. Observe Alertmanager naturally fire (via its own rule eval + keep_firing_for), not a synthetic POST."
Write-Host "  4. Confirm AlertService records an incident with Task 9's detection evidence attached."
Write-Host "  5. Record three DISTINCT timestamps: detector-clear (Task 6/8), Alertmanager-resolved"
Write-Host "     (keep_firing_for delay), recovery-verification-confirmed (Task 10) -- never blended."
Write-Host "  6. Worker-stop/restart: stop the worker process, confirm the incident does NOT close while"
Write-Host "     it is down, restart it, confirm stale telemetry alone cannot force a false recovery."
Write-Host "  7. Any action execution goes through the existing ACP/operator-approval workflow;"
Write-Host "     real Telegram notifications are stubbed/mocked in this harness, not sent for real."
Write-Host ""
Write-Host "This script, as authored, performs only step 0 (reachability). Steps 1-7 require a" -ForegroundColor Yellow
Write-Host "genuinely running compose stack plus time for natural firing/resolving and are intentionally" -ForegroundColor Yellow
Write-Host "left as documented-but-not-executed in this sandboxed environment (docker ps showed no" -ForegroundColor Yellow
Write-Host "matching compose stack when this script was written)." -ForegroundColor Yellow

exit 0
