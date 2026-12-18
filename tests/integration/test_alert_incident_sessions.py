"""Integration tests for alert ingestion, correlation, and alert detail incident linking."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.platform_kernel.config import settings

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
async def app_and_client(mongo_db):
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, mongo_db


def make_alert_payload(
    fingerprint: str = "fp-1",
    service: str = "hotel",
    alert_name: str = "HighLatency",
    labels: dict | None = None,
    group_key: str | None = None,
    status: str = "firing",
) -> dict:
    lbls = {"service": service, "alertname": alert_name, "severity": "critical"}
    if labels:
        lbls.update(labels)
    payload = {
        "status": status,
        "alerts": [
            {
                "status": status,
                "labels": lbls,
                "annotations": {"summary": f"{alert_name} on {service}"},
                "startsAt": "2026-09-14T10:00:00Z",
                "endsAt": None,
                "fingerprint": fingerprint,
            }
        ],
    }
    if group_key:
        payload["groupKey"] = group_key
    return payload


async def post_alert(
    client: httpx.AsyncClient,
    fingerprint: str,
    service: str = "hotel",
    labels: dict | None = None,
    group_key: str | None = None,
    status: str = "firing",
):
    payload = make_alert_payload(
        fingerprint=fingerprint,
        service=service,
        labels=labels,
        group_key=group_key,
        status=status,
    )
    headers = {"Authorization": f"Bearer {settings.WEBHOOK_SECRET}"}
    return await client.post("/api/v1/webhooks/alertmanager", json=payload, headers=headers)


async def test_one_hundred_duplicate_firings_create_one_incident_and_session(app_and_client):
    client, db = app_and_client

    for _ in range(100):
        resp = await post_alert(client, fingerprint="fp-storm")
        assert resp.status_code == 202

    assert await db.incidents.count_documents({}) == 1
    assert await db.chat_sessions.count_documents({}) == 1


async def test_two_alerts_on_same_service_remain_separate_without_explicit_key(app_and_client):
    client, db = app_and_client

    assert (await post_alert(client, fingerprint="fp-cpu", service="hotel")).status_code == 202
    assert (await post_alert(client, fingerprint="fp-errors", service="hotel")).status_code == 202

    assert await db.incidents.count_documents({}) == 2


async def test_explicit_incident_id_groups_distinct_fingerprints(app_and_client):
    client, db = app_and_client

    assert (await post_alert(client, fingerprint="fp-cpu", labels={"incident_id": "INC-9"})).status_code == 202
    assert (await post_alert(client, fingerprint="fp-errors", labels={"incident_id": "INC-9"})).status_code == 202

    assert await db.incidents.count_documents({}) == 1
    assert await db.incident_alerts.count_documents({}) == 2


async def test_alert_detail_contract_with_incident(app_and_client):
    client, db = app_and_client

    assert (await post_alert(client, fingerprint="fp-detail-1", service="hotel")).status_code == 202

    alert = await db.alerts.find_one({"fingerprint": "fp-detail-1"})
    incident = await db.incidents.find_one({})
    session = await db.chat_sessions.find_one({"incident_id": incident["_id"]})
    assert alert is not None and incident is not None and session is not None

    detail_resp = await client.get(f"/api/v1/alerts/{alert['_id']}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["incident"] == {
        "id": incident["_id"],
        "status": "OPEN",
        "session_id": session["_id"],
        "recovery_close_after": None,
    }


async def test_alert_detail_legacy_alert_returns_null_incident(app_and_client):
    client, db = app_and_client

    # An alert with no incident case or link.
    alert_id = "legacy-alert-1"
    await AlertRepository(db).save(
        AlertRecord(
            id=alert_id,
            fingerprint="fp-legacy",
            alert_name="LegacyAlert",
            service="legacy-svc",
            environment="production",
            severity="warning",
            status=AlertStatus.FIRING,
            starts_at=NOW,
            labels={},
            annotations={},
            received_at=NOW,
            last_seen_at=NOW,
            content_hash="legacy-hash",
            version=1,
        )
    )

    detail_resp = await client.get(f"/api/v1/alerts/{alert_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["incident"] is None
