<#
.SYNOPSIS
  Live acceptance for the ITS module: runs simulator scenarios end to end
  (simulator -> Prometheus -> Alertmanager -> aiops-its) and asserts the
  topology-aware incident outcome from config/its_scenarios.yaml `expect`.

.DESCRIPTION
  Prerequisites (stack started with the ITS profile and module enabled):
    $env:ITS_MODULE_ENABLED = "true"
    $env:INCIDENT_CLOSE_GRACE_SECONDS = "30"   # lets incidents close between scenarios
    docker compose -f infra/local/compose.yaml --profile its up -d --build

.EXAMPLE
  ./scripts/accept-its.ps1
  ./scripts/accept-its.ps1 -Scenarios power_fail,camera_fail -TimeoutSeconds 240
#>
[CmdletBinding()]
param (
    [string[]]$Scenarios = @("power_fail", "camera_fail", "uplink_cut", "out_of_order", "overheat", "lens_degrade"),
    [string]$ApiUrl = "http://localhost:8000",
    [string]$SimulatorUrl = "http://localhost:9106",
    # lens_degrade needs ~12 min: the rule waits for a mostly full 15m window.
    [int]$TimeoutSeconds = 900,
    [int]$CleanStateTimeoutSeconds = 900,
    [string]$OutputDirectory = "trace_output/its-acceptance"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$headers = @{}
if ($env:ITS_SIMULATOR_TOKEN) { $headers["X-Simulator-Token"] = $env:ITS_SIMULATOR_TOKEN }

function Invoke-RestJsonUtf8([string]$Uri, [string]$Method = "GET", [hashtable]$RequestHeaders = $headers) {
    $resp = Invoke-WebRequest -Method $Method -Uri $Uri -Headers $RequestHeaders -TimeoutSec 10 -UseBasicParsing
    $bytes = $resp.RawContentStream.ToArray()
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    if ([string]::IsNullOrWhiteSpace($text)) { return $null }
    return ($text | ConvertFrom-Json)
}

function Get-ActiveItsIncidents {
    $open = (Invoke-RestJsonUtf8 "$ApiUrl/api/v1/its/incidents?status=OPEN&limit=100").incidents
    $recovering = (Invoke-RestJsonUtf8 "$ApiUrl/api/v1/its/incidents?status=RECOVERY_PENDING&limit=100").incidents
    $items = @($open) + @($recovering) | Where-Object { $_ }
    if ($null -eq $items) { return @() }
    return @($items)
}

Write-Host "[Preflight] Checking endpoints..."
foreach ($url in @("$ApiUrl/health/live", "$SimulatorUrl/healthz", "http://localhost:9090/-/ready", "http://localhost:9093/-/ready")) {
    Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 5 | Out-Null
}
try {
    Invoke-RestJsonUtf8 "$ApiUrl/api/v1/its/topology" | Out-Null
} catch {
    throw "ITS module is disabled on the API. Set ITS_MODULE_ENABLED=true and recreate the stack."
}

$catalog = @{}
foreach ($item in (Invoke-RestJsonUtf8 "$SimulatorUrl/scenarios").scenarios) { $catalog[$item.name] = $item }

New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$results = @()

foreach ($name in $Scenarios) {
    if (-not $catalog.ContainsKey($name)) { throw "Unknown scenario '$name'" }
    $expect = $catalog[$name].expect
    Write-Host ""
    Write-Host "=== Scenario $name - $($catalog[$name].title)" -ForegroundColor Cyan

    Invoke-RestMethod -Method POST "$SimulatorUrl/recover" -Headers $headers | Out-Null
    Write-Host "[Setup] Waiting for previous ITS incidents to close..."
    $deadline = (Get-Date).AddSeconds($CleanStateTimeoutSeconds)
    while (@(Get-ActiveItsIncidents).Count -gt 0) {
        if ((Get-Date) -gt $deadline) { throw "ITS incidents did not close within $CleanStateTimeoutSeconds s" }
        Start-Sleep -Seconds 10
    }

    $started = Get-Date
    Invoke-RestMethod -Method POST "$SimulatorUrl/scenarios/$name/start" -Headers $headers | Out-Null

    $expectedRoot = "$($expect.root_alert)@$($expect.root_node)"
    $symptomsMin = if ($expect.PSObject.Properties.Name -contains "symptoms_min") { [int]$expect.symptoms_min } else { 0 }
    $expectedIncidents = if ($expect.PSObject.Properties.Name -contains "incidents") { [int]$expect.incidents } else { $null }
    $status = "FAIL"
    $observed = $null
    $deadline = $started.AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $active = @(Get-ActiveItsIncidents)
        $match = $active | Where-Object { $_.roots -contains $expectedRoot -and $_.symptom_count -ge $symptomsMin } | Select-Object -First 1
        if ($match -and ($null -eq $expectedIncidents -or $active.Count -eq $expectedIncidents)) {
            # Let late symptoms land, then confirm the outcome is stable.
            Start-Sleep -Seconds 40
            $active = @(Get-ActiveItsIncidents)
            $match = $active | Where-Object { $_.roots -contains $expectedRoot -and $_.symptom_count -ge $symptomsMin } | Select-Object -First 1
            if ($match -and ($null -eq $expectedIncidents -or $active.Count -eq $expectedIncidents)) {
                $status = "PASS"
                $observed = $match
                break
            }
        }
        $observed = $active
        Start-Sleep -Seconds 5
    }
    $elapsed = [int]((Get-Date) - $started).TotalSeconds
    $color = if ($status -eq "PASS") { "Green" } else { "Red" }
    Write-Host "[$status] $name in ${elapsed}s - expected root $expectedRoot, symptoms >= $symptomsMin" -ForegroundColor $color

    $results += [pscustomobject]@{
        scenario = $name
        status = $status
        seconds_to_converge = $elapsed
        expected_root = $expectedRoot
        observed = $observed
    }
    Invoke-RestMethod -Method POST "$SimulatorUrl/recover" -Headers $headers | Out-Null
}

$report = Join-Path $OutputDirectory ("its-acceptance-{0:yyyyMMdd-HHmmss}.json" -f (Get-Date))
$results | ConvertTo-Json -Depth 8 | Set-Content -Encoding UTF8 $report
Write-Host ""
$results | Select-Object scenario, status, seconds_to_converge, expected_root | Format-Table -AutoSize
Write-Host "Report: $report"
if ($results | Where-Object { $_.status -ne "PASS" }) { exit 1 }
