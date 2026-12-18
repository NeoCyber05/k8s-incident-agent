import pytest

from k8s_incident_agent.platform_kernel import live_events
from k8s_incident_agent.platform_kernel.live_events import MAX_NOTIFY_BYTES, publish_live_event


@pytest.fixture(autouse=True)
def reset_dispatch():
    yield
    live_events.set_local_dispatch(None)


async def test_event_is_written_to_the_outbox_immediately(mongo_db):
    await publish_live_event(mongo_db, None, "incident.updated", {"incident_id": "i-1"})

    doc = await mongo_db.outbox_events.find_one({"topic": "live.incident.updated"})
    assert doc is not None
    assert doc["payload"] == {"incident_id": "i-1"}
    assert doc["status"] == "published"


async def test_local_dispatch_is_used_when_the_handle_has_no_outbox_collection():
    received = []
    live_events.set_local_dispatch(lambda event, payload: received.append((event, payload)))

    # A bare object (no `outbox_events` attribute) stands in for a non-Mongo handle.
    await publish_live_event(object(), None, "incident.updated", {"incident_id": "i-1"})

    assert received == [("incident.updated", {"incident_id": "i-1"})]


def test_oversized_payload_is_reduced_to_reference_keys():
    big = {"run_id": "r-1", "alert_id": "a-1", "sequence": 3, "event": {"observation_summary": "x" * MAX_NOTIFY_BYTES}}

    envelope = live_events.encode_envelope("rca.trace", big)

    assert len(envelope.encode("utf-8")) <= MAX_NOTIFY_BYTES
    decoded = live_events.decode_envelope(envelope)
    assert decoded == ("rca.trace", {"run_id": "r-1", "alert_id": "a-1", "sequence": 3, "truncated": True})
