import asyncio
from datetime import datetime, timezone

import pytest

from k8s_incident_agent.chat_sessions.proactive_events import append_agent_event_once


@pytest.mark.asyncio
async def test_concurrent_publication_is_atomic_and_does_not_fake_operator_activity(mongo_db):
    now = datetime.now(timezone.utc)
    await mongo_db.chat_sessions.insert_one({
        "_id": "session", "status": "ACTIVE", "next_event_sequence": 1,
        "has_operator_activity": False,
    })
    results = await asyncio.gather(*[
        append_agent_event_once(
            mongo_db, session_id="session", event_key="rca:one",
            event_type="agent_message", payload={"content": "RCA"},
            content="RCA", run_id="rca-one", now=now,
        ) for _ in range(3)
    ])
    assert sum(results) == 1
    assert await mongo_db.chat_session_events.count_documents({}) == 1
    assert await mongo_db.chat_messages.count_documents({}) == 1
    event = await mongo_db.chat_session_events.find_one({})
    message = await mongo_db.chat_messages.find_one({})
    assert event["sequence"] == 1
    assert event["run_id"] == message["run_id"] == "rca-one"
    assert message["role"] == "ASSISTANT"
    session = await mongo_db.chat_sessions.find_one({"_id": "session"})
    assert session["next_event_sequence"] == 2
    assert session["has_operator_activity"] is False


@pytest.mark.asyncio
async def test_closed_session_does_not_receive_proactive_events(mongo_db):
    await mongo_db.chat_sessions.insert_one({"_id": "closed", "status": "CLOSED"})
    assert not await append_agent_event_once(
        mongo_db, session_id="closed", event_key="notice", event_type="agent_message",
        payload={"content": "notice"}, content="notice",
    )
    assert await mongo_db.chat_session_events.count_documents({}) == 0
