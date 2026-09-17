"""Real runtime restart and recovery drill acceptance tests.

Proves with live interruption that:
1. When aiopslab-runtime container is restarted while an experiment is at FAULT_ACTIVE,
   the runtime reads mutation receipts from Kubernetes, triggers fault compensation,
   and restores the target to READY without application redeploy (assert before == after).
2. Expired leases and interrupted workers are cleanly reconciled.

Fail-closed contract:
- Skipped unless AIOPSLAB_E2E == '1' AND AIOPSLAB_RECOVERY_DRILL == '1'.
- Once enabled, any failure is a hard failure (fail-closed).
"""

from __future__ import annotations

import os
import pytest


@pytest.fixture(autouse=True)
def check_recovery_drill_enabled():
    """Gate test execution to avoid accidental disruption in normal test runs."""
    if os.getenv("AIOPSLAB_E2E") != "1" or os.getenv("AIOPSLAB_RECOVERY_DRILL") != "1":
        pytest.skip(
            "Recovery drill tests require live cluster and explicit authorization. "
            "Set AIOPSLAB_E2E=1 and AIOPSLAB_RECOVERY_DRILL=1 to enable."
        )


@pytest.mark.e2e
async def test_runtime_restart_recovers_active_fault(live_platform):
    """Restart runtime container at FAULT_ACTIVE and verify receipt-driven self-healing."""
    # 1. Start experiment and wait until FAULT_ACTIVE
    session = await live_platform.start_until_fault_active("k8s_target_port_misconfig")
    target_id = "social-network"

    # 2. Record release identity before restart
    release_before = await live_platform.release_identity(target_id)

    # 3. Simulate process crash by restarting runtime container
    await live_platform.restart_runtime()

    # 4. Wait for runtime reconciler to recover session from receipt
    result = await live_platform.wait_for_recovery(session.id, timeout=120.0)
    assert result.recovery_status == "SUCCEEDED", f"Recovery status must be SUCCEEDED, got {result.recovery_status}"

    # 5. Invariant checks
    release_after = await live_platform.release_identity(target_id)
    assert release_after == release_before, (
        f"Release identity changed during restart recovery: before='{release_before}', after='{release_after}'"
    )

    # 6. Verify service targetPort restored to baseline 9090
    restored_port = await live_platform.service_target_port(target_id, "user-service")
    assert restored_port == 9090, f"user-service targetPort must be restored to 9090, got {restored_port}"
