"""Integration tests for alert ingestion, correlation, and alert detail incident linking."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.apps.api import create_app
from aiops_its.chat_sessions import persistence as chat_session_persistence
from aiops_its.chat_sessions.persistence import (
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
async def app_and_client():
    assert chat_session_persistence.ChatSessionModel.__tablename__ == "chat_session"
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app(session_factory=session_factory)

    with TestClient(app) as client:
        yield client, session_factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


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


def post_alert(
    client: TestClient,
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
    return client.post("/api/v1/webhooks/alertmanager", json=payload, headers=headers)


async def scalar_count(session, model) -> int:
    return await session.scalar(select(func.count()).select_from(model))


@pytest.mark.asyncio
async def test_one_hundred_duplicate_firings_create_one_incident_and_session(app_and_client):
    client, session_factory = app_and_client

    for _ in range(100):
        resp = post_alert(client, fingerprint="fp-storm")
        assert resp.status_code == 202

    async with session_factory() as session:
        assert await scalar_count(session, IncidentCaseModel) == 1
        assert await scalar_count(session, ChatSessionModel) == 1


@pytest.mark.asyncio
async def test_two_alerts_on_same_service_remain_separate_without_explicit_key(app_and_client):
    client, session_factory = app_and_client

    resp1 = post_alert(client, fingerprint="fp-cpu", service="hotel")
    assert resp1.status_code == 202
    resp2 = post_alert(client, fingerprint="fp-errors", service="hotel")
    assert resp2.status_code == 202

    async with session_factory() as session:
        assert await scalar_count(session, IncidentCaseModel) == 2


@pytest.mark.asyncio
async def test_explicit_incident_id_groups_distinct_fingerprints(app_and_client):
    client, session_factory = app_and_client

    resp1 = post_alert(client, fingerprint="fp-cpu", labels={"incident_id": "INC-9"})
    assert resp1.status_code == 202
    resp2 = post_alert(client, fingerprint="fp-errors", labels={"incident_id": "INC-9"})
    assert resp2.status_code == 202

    async with session_factory() as session:
        assert await scalar_count(session, IncidentCaseModel) == 1
        assert await scalar_count(session, IncidentAlertModel) == 2


@pytest.mark.asyncio
async def test_alert_detail_contract_with_incident(app_and_client):
    client, session_factory = app_and_client

    post_resp = post_alert(client, fingerprint="fp-detail-1", service="hotel")
    assert post_resp.status_code == 202

    async with session_factory() as session:
        alert = await session.scalar(select(AlertRecordModel).where(AlertRecordModel.fingerprint == "fp-detail-1"))
        assert alert is not None
        alert_id = alert.id

        incident = await session.scalar(select(IncidentCaseModel))
        assert incident is not None

        sess = await session.scalar(select(ChatSessionModel).where(ChatSessionModel.incident_id == incident.id))
        assert sess is not None

    detail_resp = client.get(f"/api/v1/alerts/{alert_id}")
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()

    assert detail_data["incident"] == {
        "id": incident.id,
        "status": "OPEN",
        "session_id": sess.id,
        "recovery_close_after": None,
    }


@pytest.mark.asyncio
async def test_alert_detail_legacy_alert_returns_null_incident(app_and_client):
    client, session_factory = app_and_client

    # Seed an alert directly with no incident case/link
    alert_id = "legacy-alert-1"
    async with session_factory() as session:
        alert = AlertRecordModel(
            id=alert_id,
            fingerprint="fp-legacy",
            alert_name="LegacyAlert",
            service="legacy-svc",
            environment="production",
            severity="warning",
            status="FIRING",
            starts_at=NOW,
            ends_at=None,
            labels={},
            annotations={},
            received_at=NOW,
            last_seen_at=NOW,
            content_hash="legacy-hash",
            version=1,
        )
        session.add(alert)
        await session.commit()

    detail_resp = client.get(f"/api/v1/alerts/{alert_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["incident"] is None
