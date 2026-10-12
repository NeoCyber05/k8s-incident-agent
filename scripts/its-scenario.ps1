<#
.SYNOPSIS
  Drive the ITS field-device simulator (compose profile "its").

.EXAMPLE
  ./scripts/its-scenario.ps1 -List
  ./scripts/its-scenario.ps1 -Scenario power_fail
  ./scripts/its-scenario.ps1 -Recover
  ./scripts/its-scenario.ps1 -Recover -RunId lab-run-42 -Generation 3-1
  ./scripts/its-scenario.ps1 -State
  ./scripts/its-scenario.ps1 -Device CAM-02 -Action reset_poe_port
#>
[CmdletBinding(DefaultParameterSetName = "State")]
param (
    [Parameter(ParameterSetName = "Start", Mandatory = $true)]
    [string]$Scenario,

    [Parameter(ParameterSetName = "Recover", Mandatory = $true)]
    [switch]$Recover,

    # Ordinary legacy recovery keeps working outside ownership. When a lab run
    # owns the simulator session, pass -RunId/-Generation to recover through
    # the owned /sessions/{run_id}/recover route instead of legacy /recover.
    [Parameter(ParameterSetName = "Recover")]
    [string]$RunId,

    [Parameter(ParameterSetName = "Recover")]
    [string]$Generation,

    [Parameter(ParameterSetName = "List", Mandatory = $true)]
    [switch]$List,

    [Parameter(ParameterSetName = "State")]
    [switch]$State,

    [Parameter(ParameterSetName = "Action", Mandatory = $true)]
    [string]$Device,

    [Parameter(ParameterSetName = "Action", Mandatory = $true)]
    [ValidateSet("reset_poe_port", "reboot_device")]
    [string]$Action,

    [string]$SimulatorUrl = $(if ($env:ITS_SIMULATOR_PUBLIC_URL) { $env:ITS_SIMULATOR_PUBLIC_URL } else { "http://localhost:9106" }),
    [string]$Token = $env:ITS_SIMULATOR_TOKEN
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$headers = @{}
if ($Token) { $headers["X-Simulator-Token"] = $Token }

function Invoke-Simulator([string]$Method, [string]$Path, [object]$Body = $null) {
    $params = @{
        Method         = $Method
        Uri            = "$SimulatorUrl$Path"
        Headers        = $headers
        TimeoutSec     = 10
        UseBasicParsing = $true
    }
    if ($Body) {
        $params["Body"] = ($Body | ConvertTo-Json -Depth 4)
        $params["ContentType"] = "application/json"
    }
    $resp = Invoke-WebRequest @params
    $bytes = $resp.RawContentStream.ToArray()
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    if ([string]::IsNullOrWhiteSpace($text)) { return $null }
    return ($text | ConvertFrom-Json)
}

switch ($PSCmdlet.ParameterSetName) {
    "List" {
        (Invoke-Simulator GET "/scenarios").scenarios |
            Select-Object name, title, @{ n = "steps"; e = { $_.steps.Count } } |
            Format-Table -AutoSize
    }
    "Start" {
        $result = Invoke-Simulator POST "/scenarios/$Scenario/start"
        Write-Host "[OK] Started scenario '$Scenario': $($result.started.title)" -ForegroundColor Green
    }
    "Recover" {
        if ($RunId -and $Generation) {
            Invoke-Simulator POST "/sessions/$RunId/recover" @{ generation = $Generation } | Out-Null
            Write-Host "[OK] Session '$RunId' recovered" -ForegroundColor Green
        } else {
            Invoke-Simulator POST "/recover" | Out-Null
            Write-Host "[OK] All injected faults cleared" -ForegroundColor Green
        }
    }
    "Action" {
        Invoke-Simulator POST "/devices/$Device/actions/$Action" | ConvertTo-Json -Depth 4
    }
    default {
        $body = Invoke-Simulator GET "/state"
        Write-Host "Active scenarios: $($body.active_scenarios -join ', ')"
        $body.snapshot.devices |
            Select-Object device_id, device_type, site, cabinet_id, up, poe_watts, bitrate_kbps |
            Format-Table -AutoSize
        $body.snapshot.cabinets |
            Select-Object cabinet_id, site, power_supply_ok, ups_battery_ratio, temperature_celsius, fan_rpm |
            Format-Table -AutoSize
    }
}
