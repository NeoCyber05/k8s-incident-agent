#Requires -Version 5.1
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BootstrapScript = Join-Path $RepoRoot "scripts\bootstrap-aiopslab-kind.ps1"
$InstallObsScript = Join-Path $RepoRoot "scripts\install-aiopslab-observation.ps1"
$ComposeFile = Join-Path $RepoRoot "infra\local\compose.yaml"
$KubeconfigPlaceholder = Join-Path $RepoRoot "infra\local\kubeconfig.placeholder"
$KubeconfigContainer = Join-Path $RepoRoot "infra\local\kubeconfig.container"

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Starting K8s Incident Agent Platform & Always-on Application Fleet" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

# Step 1: Bootstrap Kind cluster with 5 gateway ports
Write-Host "Step 1: Checking Kind cluster and gateway ports..." -ForegroundColor Yellow
& powershell -ExecutionPolicy Bypass -File $BootstrapScript
$bootstrapExit = $LASTEXITCODE
if ($bootstrapExit -eq 2) {
    Write-Host "[ABORT] Startup halted due to KIND_RECREATE_REQUIRED." -ForegroundColor Red
    exit 2
} elseif ($bootstrapExit -ne 0) {
    Write-Error "Kind bootstrap failed."
    exit 1
}

# Step 2: Install In-Cluster Observation Plane
Write-Host "Step 2: Ensuring Observation Plane resources..." -ForegroundColor Yellow
& powershell -ExecutionPolicy Bypass -File $InstallObsScript
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Observation plane installer reported issues, continuing startup..."
}

# Step 3: Generate container-reachable kubeconfig
Write-Host "Step 3: Generating container-reachable kubeconfig..." -ForegroundColor Yellow
try {
    $rawKube = (kubectl config view --raw --minify --flatten 2>$null | Out-String)
    if ($rawKube) {
        # Replace 127.0.0.1 and localhost with host.docker.internal for container networking
        $containerKube = $rawKube -replace "https://127.0.0.1:", "https://host.docker.internal:" -replace "https://localhost:", "https://host.docker.internal:"
        # Keep certificate verification bound to the original Kind API identity.
        $containerKube = $containerKube -replace "(?m)^(\s*)server: (https://host\.docker\.internal:\d+)\s*$", "`$1tls-server-name: 127.0.0.1`r`n`$1server: `$2"
        [System.IO.File]::WriteAllText($KubeconfigContainer, $containerKube)
        $env:KUBECONFIG_HOST_PATH = $KubeconfigContainer
        Write-Host "Wrote container kubeconfig to $KubeconfigContainer."
    }
} catch {
    Write-Warning "Could not extract kubeconfig for container; using placeholder."
}

# Step 4: Docker Compose up
Write-Host "Step 4: Launching Docker Compose stack with aiopslab-runtime..." -ForegroundColor Yellow
docker compose -f $ComposeFile up -d --build --remove-orphans
if ($LASTEXITCODE -ne 0) {
    Write-Error "docker compose up failed."
    exit 1
}
# aiopslab-runtime sits behind the "lab" profile; naming it enables that profile.
docker compose -f $ComposeFile up -d --build aiopslab-runtime
if ($LASTEXITCODE -ne 0) {
    Write-Error "docker compose up (aiopslab-runtime) failed."
    exit 1
}

# Step 5: Wait for runtime readiness
Write-Host "Step 5: Waiting for runtime and application fleet readiness..." -ForegroundColor Yellow
$maxAttempts = 30
$ready = $false
for ($i = 1; $i -le $maxAttempts; $i++) {
    try {
        $resp = Invoke-RestMethod -Uri "http://localhost:1818/runtime/readiness" -Method Get -TimeoutSec 3 -ErrorAction SilentlyContinue
        if ($resp -and $resp.ready) {
            Write-Host "Runtime and fleet are ready! ($($resp.code))" -ForegroundColor Green
            $ready = $true
            break
        }
    } catch {
        # continue waiting
    }
    Start-Sleep -Seconds 2
}

if (-not $ready) {
    Write-Host "[WARN] Application fleet is still reconciling. Check status with 'make verify'." -ForegroundColor Yellow
}

Write-Host "K8s Incident Agent startup sequence completed." -ForegroundColor Green
exit 0
