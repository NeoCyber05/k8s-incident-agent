#Requires -Version 5.1
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$ObsDir = Join-Path $RepoRoot "infra\aiopslab\observation"
$PromChart = Join-Path $RepoRoot "AIOpsLab\aiopslab\observer\prometheus\prometheus"

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "  Installing AIOpsLab In-Cluster Observation Plane" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

function Test-KubernetesResource {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    $savedPreference = $ErrorActionPreference
    try {
        # kubectl writes a not-found diagnostic to stderr for an expected miss.
        # Keep the caller fail-fast while treating that probe as a boolean check.
        $ErrorActionPreference = "Continue"
        & kubectl @Arguments 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } finally {
        $ErrorActionPreference = $savedPreference
    }
}

# 1. Ensure observe namespace exists
if (-not (Test-KubernetesResource -Arguments @("get", "ns", "observe"))) {
    Write-Host "Creating namespace 'observe'..."
    kubectl create namespace observe | Out-Null
}

# 2. Ensure target namespaces exist and opt into Istio sidecar injection
foreach ($targetNs in @("test-hotel-reservation", "test-social-network")) {
    if (-not (Test-KubernetesResource -Arguments @("get", "ns", $targetNs))) {
        Write-Host "Creating target namespace '$targetNs'..."
        kubectl create namespace $targetNs | Out-Null
    }
    kubectl label namespace $targetNs istio-injection=enabled --overwrite 2>$null | Out-Null
}

# 3. Install or upgrade Prometheus via Helm
if (Test-Path $PromChart) {
    Write-Host "Deploying in-cluster Prometheus and Alertmanager via Helm..."
    $python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $python)) {
        $python = (Get-Command python -ErrorAction Stop).Source
    }
    $promValues = Join-Path ([System.IO.Path]::GetTempPath()) ("aiopslab-prometheus-values-" + [guid]::NewGuid().ToString() + ".yaml")
    try {
        & $python (Join-Path $RepoRoot "scripts\render_aiopslab_prometheus_values.py") --output $promValues
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $promValues)) {
            throw "Could not render Prometheus values with recording and alert rules."
        }
        helm upgrade --install aiopslab-observe $PromChart --namespace observe -f $promValues --wait --timeout 5m | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Prometheus Helm installation failed."
        }
    } finally {
        Remove-Item -LiteralPath $promValues -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "Vendored Prometheus chart not found at $PromChart, skipping helm deploy."
}

# 4. Apply Loki, Alloy, Istio-telemetry, and Gateway services manifests
$manifests = @(
    (Join-Path $ObsDir "loki.yaml"),
    (Join-Path $ObsDir "alloy.yaml"),
    (Join-Path $ObsDir "istio-telemetry.yaml"),
    (Join-Path $ObsDir "gateway-services.yaml"),
    (Join-Path $ObsDir "trace-gateways.yaml")
)
$hasIstioTelemetry = Test-KubernetesResource -Arguments @(
    "get", "crd", "telemetries.telemetry.istio.io"
)

foreach ($manifest in $manifests) {
    if (Test-Path $manifest) {
        $manifestName = Split-Path $manifest -Leaf
        if ($manifestName -eq "istio-telemetry.yaml" -and -not $hasIstioTelemetry) {
            Write-Host "Skipping Istio telemetry because its CRD is not installed." -ForegroundColor Yellow
            continue
        }
        Write-Host "Applying manifest: $manifestName..."
        kubectl apply -f $manifest 2>$null | Out-Null
    }
}

foreach ($gateway in @(
    @{ Namespace = "test-hotel-reservation"; NodePort = 32003 },
    @{ Namespace = "test-social-network"; NodePort = 32004 }
)) {
    $namespace = $gateway.Namespace
    $expectedNodePort = [string]$gateway.NodePort
    $nodePort = & kubectl get service jaeger-query-gateway -n $namespace `
        -o "jsonpath={.spec.ports[?(@.name=='query-http')].nodePort}" 2>$null
    $actualNodePort = ""
    if ($null -ne $nodePort) {
        $actualNodePort = ([string]$nodePort).Trim()
    }

    if ($LASTEXITCODE -ne 0 -or $actualNodePort -ne $expectedNodePort) {
        Write-Error "Jaeger query gateway in namespace '$namespace' must expose NodePort $expectedNodePort (found '$actualNodePort')."
        exit 1
    }

    Write-Host "Verified Jaeger query gateway in namespace '$namespace' on NodePort $expectedNodePort."
}

Write-Host "Observation Plane installation completed."
exit 0
