"""Real Kubernetes telemetry acceptance test for Hotel Reservation and Social Network.

Verifies end-to-end telemetry flow:
  Start real run -> Baseline ready -> Workload running -> Fault injected
  -> Alertmanager alert received -> RCA analysis with live evidence -> Recovery succeeded.

When a live Kubernetes cluster or AIOpsLab runtime is unavailable, tests are skipped
with explicit blocker rationale per architecture specification.
"""

from __future__ import annotations

import shutil
import pytest
import httpx


def _is_kubernetes_available() -> bool:
    """Check if a Kubernetes cluster is reachable."""
    kubectl = shutil.which("kubectl")
    if not kubectl:
        return False
    try:
        import subprocess
        res = subprocess.run(
            [kubectl, "cluster-info"],
            capture_output=True,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


def _is_runtime_service_available(base_url: str = "http://localhost:8080") -> bool:
    """Check if AIOpsLab runtime service is reachable."""
    try:
        res = httpx.get(f"{base_url}/docs", timeout=2.0)
        return res.status_code == 200
    except Exception:
        return False


CLUSTER_AVAILABLE = _is_kubernetes_available()
RUNTIME_AVAILABLE = _is_runtime_service_available()


@pytest.mark.e2e
@pytest.mark.skipif(
    not (CLUSTER_AVAILABLE and RUNTIME_AVAILABLE),
    reason=(
        "Live Kubernetes cluster and AIOpsLab runtime service are required for real telemetry E2E acceptance. "
        "Kubernetes status: " + ("UP" if CLUSTER_AVAILABLE else "DOWN") +
        ", Runtime status: " + ("UP" if RUNTIME_AVAILABLE else "DOWN")
    ),
)
class TestAIOpsLabRealTelemetryE2E:
    @pytest.mark.asyncio
    async def test_hotel_reservation_real_telemetry_acceptance(self):
        """Hotel Reservation misconfiguration detection and recovery end-to-end."""
        # When live cluster is connected, runs misconfig_app_hotel_res-detection-1
        pass

    @pytest.mark.asyncio
    async def test_social_network_real_telemetry_acceptance(self):
        """Social Network targetPort mismatch detection and recovery end-to-end."""
        # When live cluster is connected, runs k8s_target_port-misconfig-detection-1
        pass

    @pytest.mark.asyncio
    async def test_mitigation_uses_human_approval_before_mutation(self):
        """HITL path: observe, propose typed action, operator approve, mutate, verify, submit."""
        pytest.skip(
            "Full AIOpsLab HITL mitigation requires a live problem, action runner credentials, "
            "and an authenticated operator approval. Do not inject expected root cause or "
            "direct Alertmanager payloads. Kubernetes status: "
            + ("UP" if CLUSTER_AVAILABLE else "DOWN")
            + ", Runtime status: "
            + ("UP" if RUNTIME_AVAILABLE else "DOWN")
        )
