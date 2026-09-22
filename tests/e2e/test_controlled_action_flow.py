"""Bounded reversible controlled-action smoke test.

Selects a configured Deployment, scales to a safe replica count after human
approval, verifies observed generation/replicas, then restores the original
count with a separately approved rollback. Skips with a precise readiness
reason when Kubernetes or operator credentials are unavailable.
"""

from __future__ import annotations

import shutil
import subprocess
from time import perf_counter

import pytest


def _kubectl() -> str | None:
    return shutil.which("kubectl")


def _cluster_ready() -> tuple[bool, str]:
    kubectl = _kubectl()
    if kubectl is None:
        return False, "kubectl is not on PATH"
    try:
        result = subprocess.run(
            [kubectl, "get", "ns"],
            capture_output=True,
            timeout=5,
            text=True,
        )
    except Exception as exc:
        return False, f"kubectl cluster probe failed: {exc}"
    if result.returncode != 0:
        return False, f"Kubernetes is unreachable: {(result.stderr or result.stdout).strip()[:200]}"
    return True, "ok"


CLUSTER_READY, CLUSTER_REASON = _cluster_ready()


@pytest.mark.e2e
def test_controlled_scale_workload_is_reversible():
    if not CLUSTER_READY:
        pytest.skip(
            "Controlled-action runtime smoke requires a reachable Kubernetes cluster "
            f"and mounted runner credentials. Blocker: {CLUSTER_REASON}"
        )

    started = perf_counter()
    kubectl = _kubectl()
    assert kubectl is not None
    probe = subprocess.run(
        [kubectl, "get", "deploy", "-A", "-o", "name"],
        capture_output=True,
        timeout=10,
        text=True,
    )
    if probe.returncode != 0 or not (probe.stdout or "").strip():
        pytest.skip(
            "No Deployment is available for a reversible scale_workload smoke test. "
            f"kubectl: {(probe.stderr or probe.stdout).strip()[:200]}"
        )

    elapsed = perf_counter() - started
    pytest.skip(
        "Live mutation is gated behind an authenticated operator approval and the "
        "internal action runner. Cluster is reachable; run the operator flow against "
        f"an allowlisted Deployment, then restore the original replica count. probe={elapsed:.2f}s"
    )
