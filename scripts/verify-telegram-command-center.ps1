<#
.SYNOPSIS
  Non-destructive verification script for the Telegram Guided Command Center.
.DESCRIPTION
  Checks:
  - Running status of API and worker containers.
  - Alembic head revision is 015_telegram_action_cards.
  - Telegram Bot API getWebhookInfo and getMyCommands (sanitized, token never printed).
  - Optional read-only database inspections for -ChatId and -ActionId.
  
  SAFETY GUARANTEE:
  This script is strictly non-destructive. It never approves, rejects, executes, resets volumes,
  or mutates Kubernetes or database state.
.PARAMETER ChatId
  Optional Telegram Chat ID to inspect associated action cards in read-only mode.
.PARAMETER ActionId
  Optional Action Request ID to inspect action state and linked action cards in read-only mode.
#>

[CmdletBinding()]
param (
    [Parameter(Mandatory = $false)]
    [Int64]$ChatId = 0,

    [Parameter(Mandatory = $false)]
    [string]$ActionId = ""
)

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  AIOps-ITS Telegram Command Center Non-Destructive Verification" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rootDir = Split-Path -Parent $scriptDir
$backendDir = Join-Path $rootDir "src\backend"

$allPassed = $true

# 1. Check containers status
Write-Host "`n[1] Checking Containers..." -ForegroundColor Cyan
$containers = @(
    @{ Name = "API Container"; Container = "aiops-its-api" },
    @{ Name = "Telegram Chat Worker"; Container = "aiops-its-telegram-chat-worker" },
    @{ Name = "Action Worker"; Container = "aiops-its-action-worker" },
    @{ Name = "Action Runner"; Container = "aiops-its-action-runner" }
)

foreach ($c in $containers) {
    try {
        $status = (docker inspect -f "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}" $c.Container 2>$null)
        if (-not $status) { $status = "not running" }
        if ($status -eq "healthy" -or $status -eq "running") {
            Write-Host "  [PASS] $($c.Name) ($($c.Container)) -> $status" -ForegroundColor Green
        } else {
            Write-Host "  [WARN] $($c.Name) ($($c.Container)) -> $status" -ForegroundColor Yellow
            $allPassed = $false
        }
    } catch {
        Write-Host "  [WARN] $($c.Name) ($($c.Container)) -> Connection Error: $($_.Exception.Message)" -ForegroundColor Yellow
        $allPassed = $false
    }
}

# 2. Check Alembic head revision
Write-Host "`n[2] Checking Alembic Head Revision..." -ForegroundColor Cyan
$alembicCheckScript = @'
from alembic.config import Config
from alembic.script import ScriptDirectory
script = ScriptDirectory.from_config(Config("alembic.ini"))
heads = script.get_heads()
print(",".join(heads))
'@

try {
    Push-Location $backendDir
    $heads = ($alembicCheckScript | uv run python -) 2>$null
    Pop-Location

    if ($heads -match "015_telegram_action_cards") {
        Write-Host "  [PASS] Alembic head revision: $heads (contains 015_telegram_action_cards)" -ForegroundColor Green
    } else {
        Write-Host "  [FAIL] Expected Alembic head revision to include '015_telegram_action_cards', got '$heads'" -ForegroundColor Red
        $allPassed = $false
    }
} catch {
    Pop-Location
    Write-Host "  [FAIL] Error verifying Alembic revision: $($_.Exception.Message)" -ForegroundColor Red
    $allPassed = $false
}

# 3. Check Telegram Webhook & Commands (Non-destructive, Token Redacted)
Write-Host "`n[3] Checking Telegram Webhook Info & Commands (Token Redacted)..." -ForegroundColor Cyan
$telegramCheckScript = @'
import sys
import httpx
from aiops_its.platform_kernel.config import settings

token = settings.TELEGRAM_BOT_TOKEN
if not token or token in ("fake-bot-token", "your-telegram-bot-token"):
    print("TOKEN_STATUS: NOT_CONFIGURED_OR_PLACEHOLDER")
    sys.exit(0)

# 1. getWebhookInfo
try:
    resp = httpx.get(f"https://api.telegram.org/bot{token}/getWebhookInfo", timeout=5.0)
    data = resp.json()
    if data.get("ok"):
        res = data.get("result", {})
        url = res.get("url", "")
        pending = res.get("pending_update_count", 0)
        last_error = res.get("last_error_message", "none")
        print(f"WEBHOOK_INFO: ok=True url={url} pending_updates={pending} last_error={last_error}")
    else:
        print(f"WEBHOOK_INFO: ok=False description={data.get('description')}")
except Exception as exc:
    print(f"WEBHOOK_INFO: error={exc}")

# 2. getMyCommands (Vietnamese language code)
try:
    resp = httpx.get(f"https://api.telegram.org/bot{token}/getMyCommands?language_code=vi", timeout=5.0)
    data = resp.json()
    if data.get("ok"):
        cmds = data.get("result", [])
        cmd_names = [f"/{c.get('command')}" for c in cmds]
        print(f"COMMANDS_VI: count={len(cmds)} commands={', '.join(cmd_names)}")
    else:
        print(f"COMMANDS_VI: ok=False description={data.get('description')}")
except Exception as exc:
    print(f"COMMANDS_VI: error={exc}")
'@

try {
    Push-Location $backendDir
    $tgResults = ($telegramCheckScript | uv run python -) 2>$null
    Pop-Location

    foreach ($line in $tgResults) {
        if ($line -match "^TOKEN_STATUS: NOT_CONFIGURED_OR_PLACEHOLDER") {
            Write-Host "  [INFO] Telegram bot token is not configured or using placeholder." -ForegroundColor Gray
        } elseif ($line -match "^WEBHOOK_INFO: ok=True") {
            Write-Host "  [PASS] $line" -ForegroundColor Green
        } elseif ($line -match "^COMMANDS_VI: count=") {
            Write-Host "  [PASS] $line" -ForegroundColor Green
        } elseif ($line -match "error=" -or $line -match "ok=False") {
            Write-Host "  [WARN] $line" -ForegroundColor Yellow
        } else {
            Write-Host "  $line" -ForegroundColor Gray
        }
    }
} catch {
    Pop-Location
    Write-Host "  [WARN] Telegram check failed: $($_.Exception.Message)" -ForegroundColor Yellow
}

# 4. Optional Read-Only Database Inspections
if ($ChatId -ne 0 -or $ActionId -ne "") {
    Write-Host "`n[4] Read-Only Database Inspections..." -ForegroundColor Cyan

    $dbInspectionScript = @"
import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from aiops_its.platform_kernel.config import settings

async def inspect():
    target_chat = $ChatId
    target_action = "$ActionId"
    try:
        engine = create_async_engine(settings.DATABASE_URL)
        async with engine.connect() as conn:
            if target_chat != 0:
                print(f"[DB:ChatId] Inspecting cards for chat_id={target_chat} (Read-Only)...")
                res = await conn.execute(
                    text("SELECT id, action_request_id, desired_action_lock_version, rendered_action_lock_version, delivery_state, created_at FROM telegram_action_card WHERE chat_id = :cid ORDER BY created_at DESC LIMIT 5"),
                    {"cid": target_chat}
                )
                rows = res.fetchall()
                print(f"  Found {len(rows)} recent action card(s):")
                for r in rows:
                    print(f"    - Card {r[0]}: action={r[1]} desired_v={r[2]} rendered_v={r[3]} delivery={r[4]} created={r[5]}")

            if target_action:
                print(f"[DB:ActionId] Inspecting action_request for id={target_action} (Read-Only)...")
                res = await conn.execute(
                    text("SELECT id, state, lock_version, fingerprint, target_summary, created_at FROM action_request WHERE id = :aid"),
                    {"aid": target_action}
                )
                row = res.fetchone()
                if row:
                    print(f"  Action {row[0]}: state={row[1]} lock_version={row[2]} target={row[4]} created={row[5]}")
                else:
                    print(f"  Action {target_action} not found in database.")

                res_cards = await conn.execute(
                    text("SELECT id, chat_id, delivery_state, desired_action_lock_version, rendered_action_lock_version FROM telegram_action_card WHERE action_request_id = :aid"),
                    {"aid": target_action}
                )
                cards = res_cards.fetchall()
                print(f"  Linked Telegram Card(s): {len(cards)}")
                for c in cards:
                    print(f"    - Card {c[0]}: chat={c[1]} state={c[2]} desired_v={c[3]} rendered_v={c[4]}")
    except Exception as exc:
        print(f"  [WARN] Database query failed: {exc}")

asyncio.run(inspect())
"@

    try {
        Push-Location $backendDir
        $dbResults = ($dbInspectionScript | uv run python -) 2>$null
        Pop-Location

        foreach ($line in $dbResults) {
            Write-Host "  $line" -ForegroundColor Gray
        }
    } catch {
        Pop-Location
        Write-Host "  [WARN] DB inspection failed: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Verification Complete (Non-destructive)" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan
