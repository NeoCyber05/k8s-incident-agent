from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import pytest

from k8s_incident_agent.bff.sse import MongoLiveEventRelay, SSEBroadcaster
from k8s_incident_agent.platform_kernel.live_events import publish_live_event
from k8s_incident_agent.platform_kernel.mongo_transactions import run_transaction


@pytest.mark.mongo
async def test_live_event_committed_in_tx_is_broadcast(mongo_db):
    broadcaster = SSEBroadcaster()
    relay = MongoLiveEventRelay(broadcaster, db=mongo_db)
    received = []

    def handle(event_name, payload):
        received.append((event_name, payload))

    broadcaster.publish_nowait = handle  # type: ignore[assignment]
    await relay.start()

    try:
        async def produce(session):
            await publish_live_event(
                mongo_db,
                session,
                "incident_updated",
                {"incident_id": "inc_99", "status": "OPEN"},
                event_id="live_ev_1",
            )

        await run_transaction(mongo_db, produce)

        # Allow change stream to catch the insert
        for _ in range(50):
            if received:
                break
            await asyncio.sleep(0.05)

        assert len(received) >= 1
        event_name, payload = received[0]
        assert event_name == "incident_updated"
        assert payload["incident_id"] == "inc_99"
    finally:
        await relay.stop()


@pytest.mark.mongo
async def test_live_event_rolled_back_in_tx_is_not_broadcast(mongo_db):
    broadcaster = SSEBroadcaster()
    relay = MongoLiveEventRelay(broadcaster, db=mongo_db)
    received = []

    def handle(event_name, payload):
        received.append((event_name, payload))

    broadcaster.publish_nowait = handle  # type: ignore[assignment]
    await relay.start()

    try:
        async def produce(session):
            await publish_live_event(
                mongo_db,
                session,
                "incident_rolled_back",
                {"incident_id": "inc_rb"},
                event_id="live_ev_rb",
            )
            raise RuntimeError("abort live event transaction")

        with pytest.raises(RuntimeError):
            await run_transaction(mongo_db, produce)

        await asyncio.sleep(0.2)
        assert len(received) == 0
    finally:
        await relay.stop()
