<#
.SYNOPSIS
  Start local developer stack with Docker Compose on Windows.
#>
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$dockerDesktop = "C:\Program Files\Docker\Docker\Docker Desktop.exe"

# Check if Docker daemon is responsive
docker info 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[INFO] Docker daemon is not running. Attempting to start Docker Desktop..." -ForegroundColor Yellow
    if (Test-Path $dockerDesktop) {
        Start-Process $dockerDesktop
        Write-Host "[INFO] Waiting for Docker Engine to start..." -ForegroundColor Yellow
        $timeout = 90
        $elapsed = 0
        while ($elapsed -lt $timeout) {
            Start-Sleep -Seconds 4
            $elapsed += 4
            docker info 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) {
                Write-Host "[SUCCESS] Docker Engine is ready!" -ForegroundColor Green
                break
            }
            Write-Host "  Waiting for Docker daemon ($elapsed/$timeout s)..." -ForegroundColor Gray
        }
    } else {
        Write-Host "[ERROR] Docker Desktop not found at '$dockerDesktop'. Please start Docker Desktop manually." -ForegroundColor Red
        exit 1
    }
}

Write-Host "[INFO] Launching Docker Compose stack (infra/local/compose.yaml)..." -ForegroundColor Cyan
docker compose -f infra/local/compose.yaml up -d --build --remove-orphans
if ($LASTEXITCODE -eq 0) {
    Write-Host "[SUCCESS] Stack started successfully!" -ForegroundColor Green
    Write-Host "  - Sample Service:  http://localhost:8001" -ForegroundColor Gray
    Write-Host "  - Prometheus:      http://localhost:9090" -ForegroundColor Gray
    Write-Host "  - Alertmanager:    http://localhost:9093" -ForegroundColor Gray
    Write-Host "  - Loki:            http://localhost:3100" -ForegroundColor Gray
    Write-Host "  - AIOps Backend:   http://localhost:8000" -ForegroundColor Gray
    Write-Host "  - Web Dashboard:   http://localhost:3000" -ForegroundColor Gray
}
