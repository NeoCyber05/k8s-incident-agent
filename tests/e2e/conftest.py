"""Pytest fixtures for live AIOpsLab E2E tests."""

from __future__ import annotations

import os
import pytest
import pytest_asyncio

from tests.e2e.live_aiopslab import LiveAIOpsLabPlatform


@pytest_asyncio.fixture
async def live_platform():
    """Fail-closed live platform fixture.

    - Skips when AIOPSLAB_E2E != '1' with an explicit reason.
    - Fails immediately (raises) when AIOPSLAB_E2E == '1' and any live dependency is unavailable.
    """
    if os.getenv("AIOPSLAB_E2E") != "1":
        pytest.skip("Requires live Kubernetes cluster and AIOpsLab runtime. Set AIOPSLAB_E2E=1 to enable.")

    platform = LiveAIOpsLabPlatform()
    # Fail-closed assertion of live platform readiness
    await platform.verify_readiness()
    yield platform
