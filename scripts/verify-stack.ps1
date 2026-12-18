<#
.SYNOPSIS
  Verify health and endpoints of the entire k8s-incident-agent local development stack.
#>

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$endpoints = @(
    @{ Name = "Sample Service Health"; Url = "http://localhost:8001/health"; ExpectedStatus = 200 },
    @{ Name = "Sample Service Metrics"; Url = "http://localhost:8001/metrics"; ExpectedStatus = 200 },
    @{ Name = "Prometheus Ready"; Url = "http://localhost:9090/-/ready"; ExpectedStatus = 200 },
    @{ Name = "Alertmanager Ready"; Url = "http://localhost:9093/-/ready"; ExpectedStatus = 200 },
    @{ Name = "Loki Ready"; Url = "http://localhost:3100/ready"; ExpectedStatus = 200 },
    @{ Name = "AIOps API Liveness"; Url = "http://localhost:8000/health/live"; ExpectedStatus = 200 },
    @{ Name = "AIOps API Readiness"; Url = "http://localhost:8000/health/ready"; ExpectedStatus = 200 },
    @{ Name = "AIOps Web Console"; Url = "http://localhost:3000"; ExpectedStatus = 200 },
    @{ Name = "AIOpsLab Runtime Readiness"; Url = "http://localhost:1818/runtime/readiness"; ExpectedStatus = 200 },
    @{ Name = "AIOpsLab Runtime Metrics"; Url = "http://localhost:1818/metrics"; ExpectedStatus = 200 }
)

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  AIOps Local Stack Verification" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

$allPassed = $true

foreach ($ep in $endpoints) {
    try {
        $res = Invoke-WebRequest -Uri $ep.Url -Method Get -TimeoutSec 3 -UseBasicParsing
        if ($res.StatusCode -eq $ep.ExpectedStatus) {
            Write-Host "[PASS] $($ep.Name) ($($ep.Url)) -> $($res.StatusCode)" -ForegroundColor Green
        } else {
            Write-Host "[FAIL] $($ep.Name) ($($ep.Url)) -> Expected $($ep.ExpectedStatus), got $($res.StatusCode)" -ForegroundColor Red
            $allPassed = $false
        }
    } catch {
        Write-Host "[FAIL] $($ep.Name) ($($ep.Url)) -> Connection Error: $($_.Exception.Message)" -ForegroundColor Red
        $allPassed = $false
    }
}

$containerChecks = @(
    @{ Name = "MongoDB container"; Container = "k8s-incident-agent-mongodb" },
    @{ Name = "Action Runner container"; Container = "k8s-incident-agent-action-runner" },
    @{ Name = "Action Worker container"; Container = "k8s-incident-agent-action-worker" },
    @{ Name = "Outbox Relay container"; Container = "k8s-incident-agent-outbox-relay" },
    @{ Name = "Telegram Chat Worker container"; Container = "k8s-incident-agent-telegram-chat-worker" },
    @{ Name = "AIOpsLab Runtime container"; Container = "k8s-incident-agent-aiopslab-runtime" }
)

foreach ($check in $containerChecks) {
    try {
        $status = (docker inspect -f "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}" $check.Container 2>$null)
        if (-not $status) { $status = "not running" }
        if ($status -eq "healthy" -or $status -eq "running") {
            Write-Host "[PASS] $($check.Name) -> $status" -ForegroundColor Green
        } else {
            Write-Host "[FAIL] $($check.Name) -> $status" -ForegroundColor Red
            $allPassed = $false
        }
    } catch {
        Write-Host "[FAIL] $($check.Name) -> Connection Error: $($_.Exception.Message)" -ForegroundColor Red
        $allPassed = $false
    }
}

Write-Host "-----------------------------------------------------------------"
if ($allPassed) {
    Write-Host "[SUCCESS] All stack components are HEALTHY and READY." -ForegroundColor Green
    exit 0
} else {
    Write-Host "[WARN] Some components are not healthy. Start stack via docker compose." -ForegroundColor Yellow
    exit 1
}
