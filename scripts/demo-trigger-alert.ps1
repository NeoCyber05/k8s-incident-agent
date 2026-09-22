<#
.SYNOPSIS
  AIOps Demo: Trigger deterministic failure mode on Sample Service and observe Alert -> RCA -> Telegram flow.
.PARAMETER Mode
  Failure mode to trigger ("high_error" or "high_latency"). Default is "high_error".
.PARAMETER DurationSeconds
  How long to hold the failure mode before resetting. Default is 45 seconds.
#>

param (
    [ValidateSet("high_error", "high_latency", "normal")]
    [string]$Mode = "high_error",
    [int]$DurationSeconds = 45,
    [string]$SampleServiceUrl = "http://localhost:8001",
    [string]$aiopsItsApiUrl = "http://localhost:8000",
    [string]$WebUrl = "http://localhost:3000"
)

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  AIOps MVP Demo: Triggering [$Mode] on Sample Service" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

try {
    # 1. Enable failure mode
    Write-Host "`n1. Enabling failure mode [$Mode] on $SampleServiceUrl..." -ForegroundColor Yellow
    $body = @{ mode = $Mode; enabled = $true } | ConvertTo-Json
    $res = Invoke-RestMethod -Uri "$SampleServiceUrl/demo/failure-mode" -Method Post -Body $body -ContentType "application/json"
    Write-Host "   -> Mode enabled: $($res.current_mode)" -ForegroundColor Green

    # 2. Generate continuous workload traffic to /work endpoint
    Write-Host "`n2. Generating continuous workload traffic to /work..." -ForegroundColor Yellow
    $elapsed = 0
    $foundAlert = $null

    # 3. Wait for Prometheus evaluation & Alertmanager webhook to AIOps
    Write-Host "`n3. Waiting for Prometheus evaluation & Alertmanager webhook to AIOps..." -ForegroundColor Yellow

    while ($elapsed -lt $DurationSeconds) {
        # Send a burst of requests to /work to trigger metrics & logs
        for ($i = 0; $i -lt 5; $i++) {
            try {
                Invoke-RestMethod -Uri "$SampleServiceUrl/work" -Method Get -TimeoutSec 2 | Out-Null
            } catch {
                # 500 error expected in high_error mode
            }
        }

        Start-Sleep -Seconds 2
        $elapsed += 2
        Write-Host "   ... traffic active, checking AIOps API ($elapsed s elapsed)"

        try {
            $alerts = Invoke-RestMethod -Uri "$aiopsItsApiUrl/api/v1/alerts?status=FIRING" -Method Get
            if ($alerts.items.Count -gt 0) {
                $foundAlert = $alerts.items[0]
                Write-Host "`n[FOUND] Firing Alert Detected in AIOps!" -ForegroundColor Green
                Write-Host "   Alert ID:    $($foundAlert.id)" -ForegroundColor Cyan
                Write-Host "   Alert Name:  $($foundAlert.alert_name)" -ForegroundColor Cyan
                Write-Host "   Severity:    $($foundAlert.severity)" -ForegroundColor Cyan
                Write-Host "   Service:     $($foundAlert.service)" -ForegroundColor Cyan
                Write-Host "   Console URL: $WebUrl/alerts/$($foundAlert.id)" -ForegroundColor Yellow
                break
            }
        } catch {
            # Ingestion or API processing
        }
    }

    if (-not $foundAlert) {
        Write-Host "`n[WARN] Alert not observed in the wait window. Check Prometheus rules or local stack." -ForegroundColor Yellow
    }

} finally {
    Write-Host "`n4. Resetting Sample Service to [normal] mode..." -ForegroundColor Yellow
    $resetBody = @{ mode = "normal"; enabled = $true } | ConvertTo-Json
    try {
        Invoke-RestMethod -Uri "$SampleServiceUrl/demo/failure-mode" -Method Post -Body $resetBody -ContentType "application/json" | Out-Null
        Write-Host "   -> Reset to normal completed." -ForegroundColor Green
    } catch {
        Write-Host "   -> Could not reset automatically." -ForegroundColor Red
    }
}
