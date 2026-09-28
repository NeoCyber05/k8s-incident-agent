import asyncio

import pytest

from aiops_its.bff.sse import LiveEventRelay, SSEBroadcaster
from aiops_its.platform_kernel.live_events import encode_envelope


class FakeConnection:
    def __init__(self):
        self.listeners = {}
        self.closed = False

    async def add_listener(self, channel, callback):
        self.listeners[channel] = callback

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_relay_forwards_notifications_to_sse_subscribers():
    broadcaster = SSEBroadcaster()
    queue: asyncio.Queue = asyncio.Queue()
    broadcaster._subscribers.add(queue)
    connection = FakeConnection()

    async def connect(dsn):
        return connection

    relay = LiveEventRelay(broadcaster, dsn="postgresql://x", channel="live", connect=connect)
    await relay.start()
    connection.listeners["live"](connection, 1, "live", encode_envelope("rca.trace", {"run_id": "r-1"}))
    message = queue.get_nowait()
    await relay.stop()

    assert message["event"] == "rca.trace"
    assert '"run_id": "r-1"' in message["data"]
    assert connection.closed is True


def test_publish_nowait_reaches_subscribers_without_awaiting():
    broadcaster = SSEBroadcaster()
    queue: asyncio.Queue = asyncio.Queue()
    broadcaster._subscribers.add(queue)

    broadcaster.publish_nowait("incident.updated", {"incident_id": "i-1"})

    assert queue.get_nowait()["event"] == "incident.updated"
