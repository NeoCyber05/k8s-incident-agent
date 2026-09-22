"""Unit tests for bounded polling helpers and timeout guarantees."""

import asyncio
import time
import pytest

from tests.e2e.live_aiopslab import LiveAIOpsLabPlatform


@pytest.mark.asyncio
async def test_wait_for_recovery_times_out_with_typed_error(monkeypatch):
    """When endpoint never succeeds, wait_for_recovery must raise TimeoutError."""
    platform = LiveAIOpsLabPlatform(runtime_url="http://localhost:19999")

    # Simulate get never returning completed
    class DummyClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url):
            class DummyResp:
                status_code = 200

                def json(self):
                    return {"phase": "WAITING_FOR_TARGET", "recovery_status": "PENDING"}

            return DummyResp()

    monkeypatch.setattr("httpx.AsyncClient", lambda *args, **kwargs: DummyClient())

    start_t = time.time()
    with pytest.raises(TimeoutError, match="timed out"):
        await platform.wait_for_recovery(session_id="test-timeout-session", timeout=1.0)
    elapsed = time.time() - start_t
    assert elapsed >= 1.0, "Must respect explicit timeout duration"
