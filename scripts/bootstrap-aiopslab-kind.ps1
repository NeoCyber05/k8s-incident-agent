#Requires -Version 5.1
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$KindConfig = Join-Path $RepoRoot "AIOpsLab\kind\kind-config-windows.yaml"

function Test-DockerEngine {
    docker info --format "{{.ServerVersion}}" 2>$null | Out-Null
    return $LASTEXITCODE -eq 0
}

Write-Host "Checking Docker engine..."
if (-not (Test-DockerEngine)) {
    Write-Host "Docker engine is not ready (dockerDesktopLinuxEngine missing or WSL docker-desktop is Stopped)."
    Write-Host "Start Docker Desktop and wait until 'wsl -l -v' shows docker-desktop as Running."
    Write-Host "Waiting up to 90s for docker info..."
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        if (Test-DockerEngine) { break }
    }
}

if (-not (Test-DockerEngine)) {
    Write-Error "Docker engine is still unreachable. Start Docker Desktop, then re-run this script."
    exit 1
}

Write-Host "Docker engine is ready."

if (-not (Get-Command kind -ErrorAction SilentlyContinue)) {
    Write-Error "kind is not available on PATH."
    exit 1
}

$savedPreference = $ErrorActionPreference
try {
    # An empty Kind installation reports "No kind clusters found" on stderr;
    # that is a normal create path, not a bootstrap failure.
    $ErrorActionPreference = "Continue"
    $clusters = @(kind get clusters 2>$null)
    $kindListExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $savedPreference
}
$requiredPorts = @("32000", "32001", "32002", "32010", "32011")

if ($clusters -notcontains "kind") {
    if (-not (Test-Path $KindConfig)) {
        Write-Error "Missing kind config: $KindConfig"
        exit 1
    }
    Write-Host "Creating kind cluster with $KindConfig"
    kind create cluster --config $KindConfig
    if ($LASTEXITCODE -ne 0) {
        Write-Error "kind create cluster failed."
        exit 1
    }
} else {
    Write-Host "kind cluster 'kind' already exists."
    # Inspect existing control-plane container port mappings
    $portMappings = docker inspect kind-control-plane --format '{{range $p, $conf := .NetworkSettings.Ports}}{{if $conf}}{{(index $conf 0).HostPort}} {{end}}{{end}}' 2>$null
    $missingPorts = @()
    foreach ($p in $requiredPorts) {
        if ($portMappings -notmatch "\b$p\b") {
            $missingPorts += $p
        }
    }

    if ($missingPorts.Count -gt 0) {
        Write-Host ""
        Write-Host "[ERROR] KIND_RECREATE_REQUIRED" -ForegroundColor Red
        Write-Host "The existing Kind cluster 'kind' is missing required port mappings: $($missingPorts -join ', ')." -ForegroundColor Yellow
        Write-Host "Required ports: 32000 (Prometheus), 32001 (Alertmanager), 32002 (Loki), 32010 (Hotel), 32011 (Social)." -ForegroundColor Yellow
        Write-Host "Per safety constraints, the cluster will NOT be automatically deleted." -ForegroundColor Yellow
        Write-Host ""
        Write-Host "To recreate the cluster with all 5 ports, run manually:" -ForegroundColor Cyan
        Write-Host "  kind delete cluster --name kind" -ForegroundColor White
        Write-Host "  powershell -ExecutionPolicy Bypass -File scripts/bootstrap-aiopslab-kind.ps1" -ForegroundColor White
        Write-Host ""
        exit 2
    }
}

kubectl config use-context kind-kind 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "kubectl context kind-kind is not available."
    exit 1
}

$nodes = (kubectl get nodes --no-headers 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $nodes) {
    Write-Error "kubectl get nodes failed."
    exit 1
}

$scText = (kubectl get sc -o wide 2>$null | Out-String)
if ($scText -notmatch "\(default\)") {
    Write-Error "No default StorageClass. Hotel Reservation PVCs will stay Pending."
    exit 1
}

Write-Host "AIOpsLab kind cluster is ready with all gateway ports verified."
exit 0
