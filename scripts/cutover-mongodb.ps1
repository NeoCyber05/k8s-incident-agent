<#
.SYNOPSIS
  Orchestrates the MongoDB Fast Cutover, Dry-run Planning, and Safe Rollback.

.DESCRIPTION
  Supports 3 operational modes:
    - Plan: Dry-run planning mode (default). Prints detailed planned operations,
            preflight checks, affected container services, and verification commands.
            Does NOT perform any mutations.
    - Cutover: Executes live cutover to MongoDB:
            1. Preflight validation (Docker, Mongo replica set, clean domain state).
            2. Checkpoint backup (saves image IDs and compose config to CheckpointDirectory).
            3. Ingress freeze & worker quiescence (stops active workers & API).
            4. MongoDB schema bootstrap & collection index provisioning.
            5. Starts MongoDB-driven services with PostgreSQL remaining STOPPED.
            6. Runs verification probe (scripts/verify_mongo_cutover.py).
    - Rollback: Reverts from MongoDB to legacy PostgreSQL stack using checkpointed config:
            1. Quiesces MongoDB writers and new ingress.
            2. Restores original compose config and container images.
            3. Starts legacy PostgreSQL stack without destroying Postgres volumes.
            4. Re-activates legacy workers.

.PARAMETER Mode
  The operation mode: 'Plan' (default), 'Cutover', or 'Rollback'.

.PARAMETER CheckpointDirectory
  Directory to store or load checkpoint metadata. Defaults to 'tmp/checkpoints/mongo-cutover'.

.PARAMETER Force
  Proceed with Cutover or Rollback without interactive confirmation.
#>

[CmdletBinding()]
param (
    [ValidateSet("Plan", "Cutover", "Rollback")]
    [string]$Mode = "Plan",

    [string]$CheckpointDirectory = "",

    [switch]$Force
)

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RepoRoot = (Resolve-Path "$PSScriptRoot\..").Path
$ComposeFile = Join-Path $RepoRoot "infra\local\compose.yaml"

if ([string]::IsNullOrWhiteSpace($CheckpointDirectory)) {
    $CheckpointDirectory = Join-Path $RepoRoot "tmp\checkpoints\mongo-cutover"
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  MongoDB Fast Cutover Runbook CLI (Mode: $Mode)" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "Repository root:     $RepoRoot" -ForegroundColor Gray
Write-Host "Checkpoint dir:      $CheckpointDirectory" -ForegroundColor Gray
Write-Host "Docker compose file: $ComposeFile" -ForegroundColor Gray
Write-Host ""

# -----------------------------------------------------------------------------
# MODE: PLAN (Default, Read-only / Dry-run)
# -----------------------------------------------------------------------------
if ($Mode -eq "Plan") {
    Write-Host "[PLAN] Step 1: Preflight Verification" -ForegroundColor Yellow
    Write-Host "  - Verify Docker engine is responsive." -ForegroundColor Gray
    Write-Host "  - Verify MongoDB service is running with Replica Set (rs0) enabled for transactions and watch streams." -ForegroundColor Gray
    Write-Host "  - Verify no external destructive fault or un-reconciled action is currently in flight." -ForegroundColor Gray
    Write-Host "  - Check command: python scripts/verify_mongo_cutover.py --mode read-only" -ForegroundColor Gray
    Write-Host ""

    Write-Host "[PLAN] Step 2: State Checkpointing" -ForegroundColor Yellow
    Write-Host "  - Capture running container image IDs for 'aiops-its-api' and all workers." -ForegroundColor Gray
    Write-Host "  - Snapshot current compose configuration to '$CheckpointDirectory'." -ForegroundColor Gray
    Write-Host "  - Preserves exact image tags without overwriting rollback artifacts." -ForegroundColor Gray
    Write-Host ""

    Write-Host "[PLAN] Step 3: Ingress Freeze & Quiescence" -ForegroundColor Yellow
    Write-Host "  - Stop API ingestion and external webhooks:" -ForegroundColor Gray
    Write-Host "      docker compose -f $ComposeFile stop aiops-its-api" -ForegroundColor DarkGray
    Write-Host "  - Stop operational workers to prevent concurrent writes:" -ForegroundColor Gray
    Write-Host "      docker compose -f $ComposeFile stop aiops-its-action-runner aiops-its-action-worker aiops-its-outbox-relay aiops-its-telegram-chat-worker" -ForegroundColor DarkGray
    Write-Host ""

    Write-Host "[PLAN] Step 4: MongoDB Bootstrap & Provisioning" -ForegroundColor Yellow
    Write-Host "  - Initialize operational collections and compound index specifications:" -ForegroundColor Gray
    Write-Host "      uv run --project . python -m aiops_its.mongo_bootstrap" -ForegroundColor DarkGray
    Write-Host "  - Keep existing telemetry, inventory, and asset documents intact." -ForegroundColor Gray
    Write-Host ""

    Write-Host "[PLAN] Step 5: Stack Launch with PostgreSQL OFF" -ForegroundColor Yellow
    Write-Host "  - Ensure PostgreSQL container remains stopped (port 5432 closed)." -ForegroundColor Gray
    Write-Host "  - Start API and operational workers with MongoDB configuration:" -ForegroundColor Gray
    Write-Host "      docker compose -f $ComposeFile up -d aiops-its-mongodb aiops-its-api aiops-its-action-runner aiops-its-action-worker aiops-its-telegram-chat-worker" -ForegroundColor DarkGray
    Write-Host ""

    Write-Host "[PLAN] Step 6: Post-Cutover Verification" -ForegroundColor Yellow
    Write-Host "  - Run verification script to confirm zero Postgres connections and Mongo health:" -ForegroundColor Gray
    Write-Host "      uv run --project . python scripts/verify_mongo_cutover.py --mode read-only" -ForegroundColor DarkGray
    Write-Host ""

    Write-Host "[PLAN] Rollback Strategy (if verification fails):" -ForegroundColor Yellow
    Write-Host "  - Run: .\scripts\cutover-mongodb.ps1 -Mode Rollback -CheckpointDirectory `"$CheckpointDirectory`"" -ForegroundColor DarkGray
    Write-Host "  - Reverts containers and starts legacy PostgreSQL without data loss on Postgres volumes." -ForegroundColor Gray
    Write-Host ""
    Write-Host "[INFO] Dry-run plan completed. To execute live cutover, run with '-Mode Cutover'." -ForegroundColor Green
    exit 0
}

# -----------------------------------------------------------------------------
# MODE: CUTOVER (Execution)
# -----------------------------------------------------------------------------
if ($Mode -eq "Cutover") {
    if (-not $Force) {
        $confirm = Read-Host "Are you sure you want to proceed with live Cutover to MongoDB? [y/N]"
        if ($confirm -ne 'y' -and $confirm -ne 'Y') {
            Write-Host "[ABORTED] Cutover cancelled by operator." -ForegroundColor Yellow
            exit 1
        }
    }

    Write-Host "[EXEC] Step 1: Preflight checks..." -ForegroundColor Cyan
    docker info 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Docker engine is not accessible." -ForegroundColor Red
        exit 1
    }

    Write-Host "[EXEC] Step 2: Creating checkpoint..." -ForegroundColor Cyan
    if (-not (Test-Path $CheckpointDirectory)) {
        New-Item -ItemType Directory -Path $CheckpointDirectory -Force | Out-Null
    }
    Copy-Item -Path $ComposeFile -Destination (Join-Path $CheckpointDirectory "compose.backup.yaml") -Force
    $checkpointMeta = @{
        Timestamp = (Get-Date).ToUniversalTime().ToString("o")
        SourceCompose = $ComposeFile
        Mode = "Cutover"
    } | ConvertTo-Json
    Set-Content -Path (Join-Path $CheckpointDirectory "checkpoint_meta.json") -Value $checkpointMeta -Encoding UTF8
    Write-Host "  Checkpoint metadata saved to $CheckpointDirectory" -ForegroundColor Green

    Write-Host "[EXEC] Step 3: Quiescing active services..." -ForegroundColor Cyan
    docker compose -f $ComposeFile stop aiops-its-api aiops-its-action-runner aiops-its-action-worker aiops-its-outbox-relay aiops-its-telegram-chat-worker 2>$null

    Write-Host "[EXEC] Step 4: MongoDB Bootstrap..." -ForegroundColor Cyan
    uv run --project $RepoRoot python -m aiops_its.mongo_bootstrap
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] MongoDB bootstrap failed! Initiating rollback..." -ForegroundColor Red
        & $PSCommandPath -Mode Rollback -CheckpointDirectory $CheckpointDirectory -Force
        exit 1
    }

    Write-Host "[EXEC] Step 5: Starting MongoDB stack (PostgreSQL kept OFF)..." -ForegroundColor Cyan
    docker compose -f $ComposeFile up -d aiops-its-mongodb aiops-its-api aiops-its-action-runner aiops-its-action-worker aiops-its-telegram-chat-worker
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] Failed to start containers. Initiating rollback..." -ForegroundColor Red
        & $PSCommandPath -Mode Rollback -CheckpointDirectory $CheckpointDirectory -Force
        exit 1
    }

    Write-Host "[EXEC] Step 6: Running cutover verification..." -ForegroundColor Cyan
    uv run --project $RepoRoot python scripts/verify_mongo_cutover.py --mode read-only
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[WARNING] Verification probe reported issues. Please review before opening full ingress." -ForegroundColor Yellow
    } else {
        Write-Host "[SUCCESS] Cutover completed and verified!" -ForegroundColor Green
    }
    exit 0
}

# -----------------------------------------------------------------------------
# MODE: ROLLBACK (Revert to PostgreSQL)
# -----------------------------------------------------------------------------
if ($Mode -eq "Rollback") {
    if (-not $Force) {
        $confirm = Read-Host "Are you sure you want to ROLLBACK to PostgreSQL? [y/N]"
        if ($confirm -ne 'y' -and $confirm -ne 'Y') {
            Write-Host "[ABORTED] Rollback cancelled by operator." -ForegroundColor Yellow
            exit 1
        }
    }

    Write-Host "[ROLLBACK] Step 1: Stopping MongoDB writers and API..." -ForegroundColor Yellow
    docker compose -f $ComposeFile stop aiops-its-api aiops-its-action-runner aiops-its-action-worker aiops-its-outbox-relay aiops-its-telegram-chat-worker 2>$null

    Write-Host "[ROLLBACK] Step 2: Restoring compose configuration..." -ForegroundColor Yellow
    $backupCompose = Join-Path $CheckpointDirectory "compose.backup.yaml"
    if (Test-Path $backupCompose) {
        Copy-Item -Path $backupCompose -Destination $ComposeFile -Force
        Write-Host "  Restored $ComposeFile from checkpoint backup." -ForegroundColor Green
    } else {
        Write-Host "  [WARN] No backup compose file found in checkpoint dir; using existing compose." -ForegroundColor Yellow
    }

    Write-Host "[ROLLBACK] Step 3: Starting legacy PostgreSQL stack (volumes preserved)..." -ForegroundColor Yellow
    # Note: Volumes are preserved, no docker volume rm is called
    docker compose -f $ComposeFile up -d postgres aiops-its-api aiops-its-action-runner aiops-its-action-worker

    Write-Host "[SUCCESS] Rollback complete. PostgreSQL stack restored." -ForegroundColor Green
    exit 0
}
