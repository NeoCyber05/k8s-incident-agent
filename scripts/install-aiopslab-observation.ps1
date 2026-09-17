#Requires -Version 5.1
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$ObsDir = Join-Path $RepoRoot "infra\aiopslab\observation"
$PromChart = Join-Path $RepoRoot "AIOpsLab\aiopslab\observer\prometheus\prometheus"

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Installing AIOpsLab In-Cluster Observation Plane" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

# 1. Ensure observe namespace exists
$nsCheck = kubectl get ns observe 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Creating namespace 'observe'..."
    kubectl create namespace observe | Out-Null
}

# 2. Ensure target namespaces exist and opt into Istio sidecar injection
foreach ($targetNs in @("test-hotel-reservation", "test-social-network")) {
    $tCheck = kubectl get ns $targetNs 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Creating target namespace '$targetNs'..."
        kubectl create namespace $targetNs | Out-Null
    }
    kubectl label namespace $targetNs istio-injection=enabled --overwrite 2>$null | Out-Null
}

# 3. Install or upgrade Prometheus via Helm
$promValues = Join-Path $ObsDir "prometheus-values.yaml"
if (Test-Path $PromChart) {
    Write-Host "Deploying in-cluster Prometheus and Alertmanager via Helm..."
    helm upgrade --install aiopslab-observe $PromChart --namespace observe -f $promValues | Out-Null
} else {
    Write-Host "Vendored Prometheus chart not found at $PromChart, skipping helm deploy."
}

# 4. Apply Loki, Alloy, Istio-telemetry, and Gateway services manifests
$manifests = @(
    (Join-Path $ObsDir "loki.yaml"),
    (Join-Path $ObsDir "alloy.yaml"),
    (Join-Path $ObsDir "istio-telemetry.yaml"),
    (Join-Path $ObsDir "gateway-services.yaml")
)

foreach ($manifest in $manifests) {
    if (Test-Path $manifest) {
        Write-Host "Applying manifest: $(Split-Path $manifest -Leaf)..."
        kubectl apply -f $manifest 2>$null | Out-Null
    }
}

Write-Host "Observation Plane installation completed."
exit 0
