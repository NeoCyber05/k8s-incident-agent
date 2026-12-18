"""Integration tests for concurrent alert webhook ingestion and incident races on MongoDB."""

from datetime import datetime, timezone
import httpx
import pytest

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.chat_sessions.domain import IncidentStatus
from k8s_incident_agent.platform_kernel.config import settings


@pytest.fixture
def valid_headers():
    return {
        "Authorization": f"Bearer {settings.WEBHOOK_SECRET}",
        "Content-Type": "application/json",
    }


@pytest.fixture
async def mongo_alert_client(mongo_db):
    app = create_app(db=mongo_db)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_duplicate_webhook_keeps_one_incident_and_session(mongo_db, mongo_alert_client, valid_headers):
    payload = {
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "fingerprint": "fp1",
                "labels": {"alertname": "CameraOffline", "node_id": "CAM-01"},
                "startsAt": "2026-10-12T00:00:00Z",
            }
        ],
    }
    first = await mongo_alert_client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=payload)
    second = await mongo_alert_client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=payload)
    assert first.status_code == second.status_code == 202
    assert first.json()["accepted"] == 1
    assert second.json()["accepted"] == 0
    assert second.json()["duplicate"] == 1

    assert await mongo_db.alerts.count_documents({"fingerprint": "fp1"}) == 1
    assert await mongo_db.incidents.count_documents({}) == 1
    assert await mongo_db.chat_sessions.count_documents({}) == 1


@pytest.mark.asyncio
async def test_reopening_lifecycle_transitions_incident_back_to_open(mongo_db, mongo_alert_client, valid_headers):
    firing_payload = {
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "fingerprint": "fp_reopen",
                "labels": {"alertname": "LinkDown", "service": "network-gw"},
                "startsAt": "2026-10-12T01:00:00Z",
            }
        ],
    }
    # 1. First firing -> incident OPEN
    res1 = await mongo_alert_client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=firing_payload)
    assert res1.status_code == 202
    inc = await mongo_db.incidents.find_one({})
    assert inc is not None
    assert inc["status"] == IncidentStatus.OPEN.value

    # 2. Resolved -> incident RECOVERY_PENDING
    resolved_payload = {
        "status": "resolved",
        "alerts": [
            {
                "status": "resolved",
                "fingerprint": "fp_reopen",
                "labels": {"alertname": "LinkDown", "service": "network-gw"},
                "startsAt": "2026-10-12T01:00:00Z",
                "endsAt": "2026-10-12T01:10:00Z",
            }
        ],
    }
    res2 = await mongo_alert_client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=resolved_payload)
    assert res2.status_code == 202
    inc2 = await mongo_db.incidents.find_one({"_id": inc["_id"]})
    assert inc2["status"] == IncidentStatus.RECOVERY_PENDING.value
    assert inc2["recovery_started_at"] is not None

    # 3. New firing alert arrives -> incident reopens to OPEN
    refire_payload = {
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "fingerprint": "fp_reopen",
                "labels": {"alertname": "LinkDown", "service": "network-gw"},
                "startsAt": "2026-10-12T01:15:00Z",
            }
        ],
    }
    res3 = await mongo_alert_client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=refire_payload)
    assert res3.status_code == 202
    inc3 = await mongo_db.incidents.find_one({"_id": inc["_id"]})
    assert inc3["status"] == IncidentStatus.OPEN.value
    assert inc3["recovery_started_at"] is None
    assert inc3["close_after"] is None


@pytest.mark.asyncio
async def test_resolved_observation_does_not_close_incident_with_active_alerts(
    mongo_db, mongo_alert_client, valid_headers
):
    # Two firing alerts correlating to the same incident (upstream incident_id, policy rule 1)
    payload = {
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "fingerprint": "fp_multi_1",
                "labels": {"alertname": "DiskFull", "service": "storage-srv", "incident_id": "inc-storage"},
                "startsAt": "2026-10-12T02:00:00Z",
            },
            {
                "status": "firing",
                "fingerprint": "fp_multi_2",
                "labels": {"alertname": "InodeExhausted", "service": "storage-srv", "incident_id": "inc-storage"},
                "startsAt": "2026-10-12T02:01:00Z",
            },
        ],
    }
    res1 = await mongo_alert_client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=payload)
    assert res1.status_code == 202
    assert await mongo_db.incidents.count_documents({}) == 1

    # Resolve only one of them
    res_one = {
        "status": "resolved",
        "alerts": [
            {
                "status": "resolved",
                "fingerprint": "fp_multi_1",
                "labels": {"alertname": "DiskFull", "service": "storage-srv", "incident_id": "inc-storage"},
                "startsAt": "2026-10-12T02:00:00Z",
                "endsAt": "2026-10-12T02:05:00Z",
            }
        ],
    }
    res2 = await mongo_alert_client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=res_one)
    assert res2.status_code == 202

    # Incident must remain OPEN because fp_multi_2 is still firing
    inc = await mongo_db.incidents.find_one({})
    assert inc["status"] == IncidentStatus.OPEN.value
