# scripts/test-aiopslab-runtime-recovery.ps1
# Chaos & Recovery Drill: Dual Container Interruption & Expired Lease Recovery
# Proves receipt-driven self-healing when both runtime and worker processes crash.

[CmdletBinding()]
param (
    [Parameter(Mandatory = $false)]
    [string]$Application = "social-network",

    [Parameter(Mandatory = $false)]
    [string]$Scenario = "k8s_target_port_misconfig",

    [Parameter(Mandatory = $false)]
    [int]$LeaseDurationSeconds = 60,

    [Parameter(Mandatory = $false)]
    [string]$RuntimeUrl = "http://localhost:1818"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$libPath = Join-Path $scriptDir "lib\AIOpsLabAcceptance.psm1"
Import-Module $libPath -Force

Write-Host "=========================================================="
Write-Host " K8s Incident Agent Dual Container & Expired Lease Recovery Drill"
Write-Host " Target Application: $Application"
Write-Host " Scenario:           $Scenario"
Write-Host "=========================================================="

$context = Initialize-AIOpsLabAcceptanceContext `
    -ApplicationId $Application `
    -ScenarioId $Scenario `
    -RuntimeUrl $RuntimeUrl

$sessionId = $null
$exitCode = 0

try {
    # 1. Assert initial baseline readiness
    Assert-ObservationPlaneReady -Context $context -TimeoutSeconds 60

    # 2. Start session and wait for FAULT_ACTIVE
    Write-Host "[Step 1] Injecting fault mutation until FAULT_ACTIVE..."
    $exp = Invoke-ScenarioMutation -Context $context -TimeoutSeconds 90
    $sessionId = $context.SessionId

    # 3. Simulate process crash: Stop both worker and runtime containers
    Write-Host "[Step 2] Simulating total controller crash: stopping worker and runtime containers..."
    docker stop k8s-incident-agent-lab-worker 2>$null | Out-Null
    docker stop aiopslab-runtime 2>$null | Out-Null
    Write-Host "Both containers stopped."

    # 4. Wait for Lease TTL + 5 seconds buffer
    $waitSec = $LeaseDurationSeconds + 5
    Write-Host "[Step 3] Waiting $waitSec seconds for Kubernetes Lease to expire..."
    Start-Sleep -Seconds $waitSec

    # 5. Start runtime only to trigger orphan receipt reconciliation
    Write-Host "[Step 4] Starting aiopslab-runtime container alone..."
    docker start aiopslab-runtime | Out-Null
    Start-Sleep -Seconds 8

    # 6. Verify runtime reconciles orphaned session
    Write-Host "[Step 5] Awaiting automatic receipt reconciliation and fault compensation..."
    $recovered = $false
    $pollStart = Get-Date
    while (((Get-Date) - $pollStart).TotalSeconds -lt 120) {
        try {
            $statusResp = Invoke-RestMethod -Uri "$RuntimeUrl/runtime/experiments/$sessionId" -Method Get -TimeoutSec 5 -UseBasicParsing
            if ($statusResp.recovery_status -eq "SUCCEEDED" -or $statusResp.phase -in @("COMPLETED", "RECOVERED")) {
                Write-Host "Orphan session $sessionId successfully reconciled by runtime."
                $recovered = $true
                break
            }
        } catch {
            # continue polling
        }
        Start-Sleep -Seconds 3
    }

    if (-not $recovered) {
        throw "Runtime failed to reconcile orphaned session within 120 seconds."
    }

    # 7. Restart worker container
    Write-Host "[Step 6] Restarting k8s-incident-agent-lab-worker..."
    docker start k8s-incident-agent-lab-worker | Out-Null
    Start-Sleep -Seconds 5

    # 8. Verify target application returns to READY
    Write-Host "[Step 7] Verifying target application returns to READY..."
    $targetReady = Wait-ForTargetState -Context $context -DesiredState "READY" -TimeoutSeconds 60
    Write-Host "Target '$Application' successfully verified in READY state."

    Write-Host "=========================================================="
    Write-Host " Recovery Drill PASSED: Receipt-driven self-healing verified!"
    Write-Host "=========================================================="
}
catch {
    Write-Error "Recovery Drill FAILED: $_"
    $exitCode = 1
}
finally {
    # Fail-closed safety cleanup: Ensure both containers are running
    Write-Host "Executing cleanup in finally block..."
    try {
        docker start aiopslab-runtime 2>$null | Out-Null
        docker start k8s-incident-agent-lab-worker 2>$null | Out-Null
    } catch {
        Write-Warning "Failed to ensure containers started in finally: $_"
    }

    if ($sessionId) {
        try {
            Request-ScenarioRecovery -Context $context -TimeoutSeconds 30
        } catch {
            Write-Warning "Recovery call in finally encountered: $_"
        }
    }

    if ($exitCode -ne 0) {
        exit $exitCode
    }
}
