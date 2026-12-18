from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import pytest
from pymongo.errors import DuplicateKeyError

from k8s_incident_agent.platform_kernel.mongo_messaging import (
    MongoInboxRepository,
    MongoOutboxRepository,
)
from k8s_incident_agent.platform_kernel.mongo_transactions import run_transaction


@pytest.mark.mongo
async def test_inbox_marker_rolls_back_with_business_failure(mongo_db):
    async def consume(session):
        await MongoInboxRepository(mongo_db).claim("rca", "ev1", session=session)
        raise RuntimeError("domain failure")

    with pytest.raises(RuntimeError, match="domain failure"):
        await run_transaction(mongo_db, consume)

    assert await mongo_db.inbox_events.count_documents({}) == 0


@pytest.mark.mongo
async def test_duplicate_inbox_claim_raises_duplicate_key_error(mongo_db):
    async def consume_first(session):
        await MongoInboxRepository(mongo_db).claim("rca", "ev2", session=session)

    await run_transaction(mongo_db, consume_first)
    assert await MongoInboxRepository(mongo_db).is_processed("rca", "ev2") is True

    # Duplicate claim within a second transaction raises DuplicateKeyError
    async def consume_second(session):
        await MongoInboxRepository(mongo_db).claim("rca", "ev2", session=session)

    with pytest.raises(DuplicateKeyError):
        await run_transaction(mongo_db, consume_second)


@pytest.mark.mongo
async def test_outbox_append_and_fenced_relay(mongo_db):
    outbox = MongoOutboxRepository(mongo_db)

    async def produce(session):
        await outbox.append(
            event_id="evt_100",
            topic="alerts.normalized.v1",
            partition_key="fp_100",
            payload={"key": "val"},
            session=session,
        )

    await run_transaction(mongo_db, produce)

    now = datetime.now(timezone.utc)
    claim = await outbox.claim("evt_100", worker_id="relay_1", now=now, lease_seconds=30)
    assert claim is not None
    assert claim.work_id == "evt_100"

    from datetime import timedelta
    past_now = now + timedelta(seconds=100)
    stale_marked = await outbox.mark_published(claim, now=past_now)
    assert stale_marked is False

    # Marking with valid lease succeeds
    marked = await outbox.mark_published(claim, now=now)
    assert marked is True

    doc = await mongo_db.outbox_events.find_one({"_id": "evt_100"})
    assert doc["status"] == "published"
    assert doc["published_at"] is not None
