"""Fleet baseline soak acceptance test.

Proves that both always-on target applications (hotel-reservation and social-network)
maintain READY state with fresh telemetry under baseline traffic for 10 minutes.
"""

from __future__ import annotations

import pytest


@pytest.mark.e2e
@pytest.mark.parametrize("target_id", ["hotel-reservation", "social-network"])
async def test_target_remains_ready_with_fresh_evidence(target_id, live_platform):
    """Verify target stability under baseline traffic for 10 minutes (40 samples of 15s)."""
    samples = await live_platform.observe_target(target_id, duration_seconds=600)
    assert len(samples) > 0, "Soak must produce at least one sample"
    assert all(item.state == "READY" for item in samples), (
        f"All samples for {target_id} must have state == 'READY'"
    )
    assert samples[-1].baseline_success_ratio >= 0.95, (
        f"Baseline traffic success ratio for {target_id} must be >= 0.95, got {samples[-1].baseline_success_ratio}"
    )
    assert samples[-1].metric_age_seconds <= 60, (
        f"Canonical metric age for {target_id} must be <= 60s, got {samples[-1].metric_age_seconds}"
    )
    assert samples[-1].log_age_seconds <= 60, (
        f"Log freshness in Loki for {target_id} must be <= 60s, got {samples[-1].log_age_seconds}"
    )
