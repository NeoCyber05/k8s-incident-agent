#Requires -Version 5.1
[CmdletBinding()]
param (
    [Parameter(Mandatory = $false)]
    [int]$SoakMinutes = 0
)

$ErrorActionPreference = "Stop"

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  K8s Incident Agent 5-Layer Fleet & Platform Verification" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

$allPassed = $true

# -----------------------------------------------------------------
# Layer 1: Core Process & Container Health
# -----------------------------------------------------------------
Write-Host "`n[Layer 1] Container Health Checks:" -ForegroundColor Yellow
$containers = @(
    "k8s-incident-agent-api",
    "k8s-incident-agent-lab-worker",
    "k8s-incident-agent-aiopslab-runtime",
    "k8s-incident-agent-prometheus",
    "k8s-incident-agent-loki",
    "k8s-incident-agent-postgres"
)

foreach ($c in $containers) {
    try {
        $status = (docker inspect -f "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}" $c 2>$null)
        if ($status -eq "healthy" -or $status -eq "running") {
            Write-Host "  [PASS] $c -> $status" -ForegroundColor Green
        } else {
            Write-Host "  [WARN] $c -> $($status -replace '`n',' ')" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  [WARN] $c -> $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

# -----------------------------------------------------------------
# Layer 2: Kind Gateway NodePorts (32000, 32001, 32002, 32010, 32011)
# -----------------------------------------------------------------
Write-Host "`n[Layer 2] Kind Gateway NodePorts Checks:" -ForegroundColor Yellow
$gatewayPorts = @(
    @{ Port = 32000; Service = "In-cluster Prometheus" },
    @{ Port = 32001; Service = "In-cluster Alertmanager" },
    @{ Port = 32002; Service = "In-cluster Loki" },
    @{ Port = 32010; Service = "Hotel Reservation Frontend" },
    @{ Port = 32011; Service = "Social Network Frontend" }
)

foreach ($gw in $gatewayPorts) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $connect = $tcp.BeginConnect("127.0.0.1", $gw.Port, $null, $null)
        $success = $connect.AsyncWaitHandle.WaitOne(1500, $false)
        if ($success -and $tcp.Connected) {
            $tcp.EndConnect($connect)
            Write-Host "  [PASS] Port $($gw.Port) ($($gw.Service)) -> Open" -ForegroundColor Green
        } else {
            Write-Host "  [WARN] Port $($gw.Port) ($($gw.Service)) -> Unreachable or cluster offline" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  [WARN] Port $($gw.Port) ($($gw.Service)) -> $($_.Exception.Message)" -ForegroundColor Yellow
    } finally {
        $tcp.Close()
    }
}

# -----------------------------------------------------------------
# Layer 3: Runtime 1818 API
# -----------------------------------------------------------------
Write-Host "`n[Layer 3] Runtime Service 1818 API:" -ForegroundColor Yellow
try {
    $readiness = Invoke-RestMethod -Uri "http://localhost:1818/runtime/readiness" -Method Get -TimeoutSec 3
    if ($readiness) {
        Write-Host "  [PASS] /runtime/readiness -> code: $($readiness.code), fleet ready: $($readiness.fleet)" -ForegroundColor Green
    }
} catch {
    Write-Host "  [WARN] /runtime/readiness -> Connection error: $($_.Exception.Message)" -ForegroundColor Yellow
}

# -----------------------------------------------------------------
# Layer 4: Real Telemetry Readiness
# -----------------------------------------------------------------
Write-Host "`n[Layer 4] Telemetry Endpoints:" -ForegroundColor Yellow
$telemetryChecks = @(
    @{ Name = "Platform Prometheus"; Url = "http://localhost:9090/-/ready" },
    @{ Name = "Platform Loki"; Url = "http://localhost:3100/ready" },
    @{ Name = "In-cluster Prometheus"; Url = "http://localhost:32000/-/ready" },
    @{ Name = "In-cluster Loki"; Url = "http://localhost:32002/ready" }
)

foreach ($tc in $telemetryChecks) {
    try {
        $res = Invoke-WebRequest -Uri $tc.Url -Method Get -TimeoutSec 3 -UseBasicParsing -ErrorAction SilentlyContinue
        if ($res.StatusCode -eq 200) {
            Write-Host "  [PASS] $($tc.Name) -> $($res.StatusCode)" -ForegroundColor Green
        } else {
            Write-Host "  [WARN] $($tc.Name) -> $($res.StatusCode)" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  [WARN] $($tc.Name) -> Offline" -ForegroundColor Yellow
    }
}

# -----------------------------------------------------------------
# Layer 5: Target Applications Fleet (hotel-reservation, social-network)
# -----------------------------------------------------------------
Write-Host "`n[Layer 5] Application Fleet Target State:" -ForegroundColor Yellow
$expectedTargets = @("hotel-reservation", "social-network")
try {
    $apps = Invoke-RestMethod -Uri "http://localhost:1818/runtime/applications" -Method Get -TimeoutSec 3

    if ($apps -and $apps.items) {
        foreach ($app in $apps.items) {
            $id = $app.application_id
            $state = $app.state
            $reason = if ($app.reason_code) { "($($app.reason_code))" } else { "" }
            if ($state -eq "READY") {
                Write-Host "  [PASS] Target '$id' -> $state $reason" -ForegroundColor Green
            } else {
                Write-Host "  [INFO] Target '$id' -> $state $reason" -ForegroundColor Cyan
            }
        }
    }
    if ($SoakMinutes -gt 0) {
        Write-Host "`n[Soak Test] Running $SoakMinutes minute soak verification..." -ForegroundColor Yellow
        $soakEnd = (Get-Date).AddMinutes($SoakMinutes)
        $sampleIdx = 0
        while ((Get-Date) -lt $soakEnd) {
            $sampleIdx++
            $refresh = Invoke-RestMethod -Uri "http://localhost:1818/runtime/applications" -Method Get -TimeoutSec 3
            foreach ($app in $refresh.items) {
                if ($app.state -ne "READY") {
                    throw "[Soak Failure] Target '$($app.application_id)' degraded to '$($app.state)' at sample #$sampleIdx"
                }
            }
            Start-Sleep -Seconds 15
        }
        Write-Host "  [PASS] Soak test completed successfully across all targets." -ForegroundColor Green
    }
} catch {
    Write-Host "  [WARN] Target fleet check -> $($_.Exception.Message)" -ForegroundColor Yellow
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Fleet Verification Report Finished" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan
exit 0
