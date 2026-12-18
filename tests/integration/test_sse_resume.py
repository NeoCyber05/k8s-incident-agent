import asyncio
import json
import pytest
from unittest.mock import AsyncMock

from k8s_incident_agent.bff.sse import SSEBroadcaster


@pytest.mark.asyncio
async def test_sse_broadcaster_subscribe_and_broadcast():
    broadcaster = SSEBroadcaster()
    mock_request = AsyncMock()
    mock_request.is_disconnected.return_value = False

    gen = broadcaster.subscribe(mock_request)

    # 1. First event is always the connected confirmation
    connected_msg = await anext(gen)
    assert "event: connected" in connected_msg
    assert '"status": "connected"' in connected_msg

    # 2. Broadcast an event
    await broadcaster.broadcast("alert.updated", {"alert_id": "a-123", "status": "FIRING"})

    # 3. Next message in generator is our broadcast event
    broadcast_msg = await anext(gen)
    assert "event: alert.updated" in broadcast_msg
    assert "a-123" in broadcast_msg
