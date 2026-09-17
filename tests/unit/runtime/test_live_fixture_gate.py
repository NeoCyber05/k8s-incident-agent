"""Unit tests for live platform dual-behavior gating contract."""

import os
import pytest
from _pytest.outcomes import Skipped

from tests.e2e.conftest import live_platform
from tests.e2e.live_aiopslab import LiveAIOpsLabPlatform


@pytest.mark.asyncio
async def test_live_platform_skips_when_flag_not_set(monkeypatch):
    """When AIOPSLAB_E2E != '1', fixture must safely skip."""
    monkeypatch.delenv("AIOPSLAB_E2E", raising=False)

    generator = live_platform.__wrapped__()
    with pytest.raises(Skipped, match="Requires live Kubernetes cluster and AIOpsLab runtime"):
        await generator.__anext__()


@pytest.mark.asyncio
async def test_live_platform_fails_closed_when_flag_is_one_and_service_down(monkeypatch):
    """When AIOPSLAB_E2E == '1' and dependencies are unreachable, fixture must FAIL-CLOSED (raise)."""
    monkeypatch.setenv("AIOPSLAB_E2E", "1")
    monkeypatch.setenv("PROMETHEUS_URL", "http://127.0.0.1:59999")  # Non-existent port

    generator = live_platform.__wrapped__()
    with pytest.raises(RuntimeError, match="Fail-closed"):
        await generator.__anext__()
