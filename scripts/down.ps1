<#
.SYNOPSIS
  Stop local developer stack with Docker Compose on Windows.
#>
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host "[INFO] Stopping Docker Compose stack (infra/local/compose.yaml)..." -ForegroundColor Cyan
docker compose -f infra/local/compose.yaml down --remove-orphans
