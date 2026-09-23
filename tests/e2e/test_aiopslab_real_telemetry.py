"""Real Kubernetes telemetry acceptance tests for Hotel Reservation and Social Network.

Proves with retained runtime evidence that:
1. Both always-on applications run on Kind cluster 'kind-kind'.
2. Fault injection triggers real telemetry divergence.
3. In-cluster Prometheus and Alertmanager fire alerts naturally via webhook.
4. Live RCA analyzes Loki logs and Prometheus metrics.
5. Fault compensation and recovery restores baseline without application redeploy (before == after).
6. Alert resolves in Alertmanager.

Fail-closed contract:
- If AIOPSLAB_E2E != '1': safely skip tests with clear explanation.
- If AIOPSLAB_E2E == '1': fail-closed assertion on real infrastructure.
"""

from __future__ import annotations

import pytest


@pytest.mark.e2e
async def test_hotel_real_session_completes_without_redeploy(live_platform):
    """Hotel Reservation scenario: misconfig_app_hotel_res.

    Verifies natural alert firing, live RCA, recovery, and release identity preservation.
    """
    before = await live_platform.release_identity("hotel-reservation")
    result = await live_platform.run_scenario("aiopslab", "misconfig_app_hotel_res")
    after = await live_platform.release_identity("hotel-reservation")

    assert result.states[-1] == "COMPLETED", f"Session must reach COMPLETED, got {result.states}"
    assert result.alert_id, "Alert must be detected by Alertmanager"
    assert result.rca_run_id, "RCA run ID must be recorded"
    assert result.recovery_status == "SUCCEEDED", f"Recovery must succeed, got {result.recovery_status}"
    assert result.alert_status == "RESOLVED", f"Alert must reach RESOLVED, got {result.alert_status}"
    assert after == before, f"Release identity invariant violated: before='{before}', after='{after}'"
    assert result.direct_alert_calls == 0, "Zero fake alert calls policy: alert must fire naturally"


@pytest.mark.e2e
async def test_social_target_port_session_restores_baseline(live_platform):
    """Social Network scenario: k8s_target_port_misconfig.

    Verifies Service targetPort changes 9090 -> 9999 -> 9090, recovery, and target READY.
    """
    # 1. Verify baseline targetPort
    initial_port = await live_platform.service_target_port("social-network", "user-service")
    assert initial_port == 9090, f"Baseline targetPort must be 9090, got {initial_port}"

    # 2. Run scenario
    result = await live_platform.run_scenario("aiopslab", "k8s_target_port_misconfig")

    # 3. Assertions
    assert result.observed_fault.get("target_port") == 9999, (
        f"Observed fault must capture mutated port 9999, got {result.observed_fault.get('target_port')}"
    )
    assert result.alert_id and result.rca_run_id, "Alert ID and RCA run ID must be recorded"
    assert result.alert_status == "RESOLVED", "Alert must resolve after fault compensation"

    # 4. Verify targetPort restored and target state READY
    restored_port = await live_platform.service_target_port("social-network", "user-service")
    assert restored_port == 9090, f"Restored targetPort must be 9090, got {restored_port}"
    target_state = await live_platform.target_state("social-network")
    assert target_state == "READY", f"Target must return to READY state, got {target_state}"
