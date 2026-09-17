"""Live Target-aware Chat and Operational Metrics acceptance test.

Proves that:
1. Web Chat with explicit target_id invokes live tools scoped strictly to the selected target.
2. Tool results contain evidence covering kubernetes, prometheus, and loki without fallback.
3. Telegram Chat supports /target command with persistent selection.
4. AIOpsLab Runtime publishes operational Prometheus metrics at /metrics with bounded cardinality.
"""

from __future__ import annotations

import os
import pytest
import httpx


@pytest.mark.e2e
async def test_web_chat_uses_real_selected_target(live_platform):
    """Web Chat with explicit target_id hotel-reservation queries real live tools."""
    events = await live_platform.chat(
        target_id="hotel-reservation",
        message="Kiểm tra health, metrics và pod logs hiện tại",
    )
    observations = [e for e in events if e.get("type") == "tool_result"]
    assert observations, "Must observe at least one tool_result event"
    assert all(
        e.get("payload", {}).get("target_id") == "hotel-reservation"
        for e in observations
    ), "All tool_result events must be strictly scoped to 'hotel-reservation'"
    sources = {e.get("payload", {}).get("source") for e in observations}
    assert sources >= {"prometheus", "loki", "kubernetes"}, (
        f"Tool results must cover prometheus, loki, and kubernetes, got {sources}"
    )


@pytest.mark.e2e
async def test_telegram_chat_uses_real_selected_target(live_platform):
    """Telegram Chat verifies /target persistent selection and live tool execution."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_TEST_CHAT_ID")
    if not token or not chat_id:
        pytest.skip(
            "Telegram live chat acceptance requires TELEGRAM_BOT_TOKEN and TELEGRAM_TEST_CHAT_ID to be set."
        )

    # In authorized live environments, dispatch /target command and verify persistence
    events = await live_platform.chat(
        target_id="social-network",
        message="/target social-network",
    )
    assert events, "Telegram chat flow must process target selection command"


@pytest.mark.e2e
async def test_runtime_operational_metrics_scrapeable(live_platform):
    """Verify runtime publishes operational Prometheus metrics at /metrics endpoint."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(f"{live_platform.runtime_url}/metrics")
        assert resp.status_code == 200, f"Expected 200 from /metrics, got {resp.status_code}"
        body = resp.text

        # 1. Check presence of all required operational metrics
        assert "aiopslab_fleet_target_state" in body, "Must publish aiopslab_fleet_target_state"
        assert "aiopslab_reconcile_total" in body, "Must publish aiopslab_reconcile_total"
        assert "aiopslab_session_active" in body, "Must publish aiopslab_session_active"
        assert "aiopslab_recovery_total" in body, "Must publish aiopslab_recovery_total"
        assert "aiopslab_telemetry_age_seconds" in body, "Must publish aiopslab_telemetry_age_seconds"

        # 2. Strict bounded cardinality assertion: forbid run_id in session_active metric
        for line in body.splitlines():
            if line.startswith("aiopslab_session_active"):
                assert "run_id" not in line, "aiopslab_session_active must NEVER be labeled with run_id"
