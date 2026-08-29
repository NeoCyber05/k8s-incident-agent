import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.apps.api import create_app
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base, OutboxEventModel
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.rca.persistence import RcaRunModel


@pytest.fixture
async def app_and_client():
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


@pytest.fixture
def firing_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def resolved_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "resolved.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def valid_headers():
    return {
        "Authorization": f"Bearer {settings.WEBHOOK_SECRET}",
        "Content-Type": "application/json",
    }


@pytest.mark.asyncio
async def test_retried_firing_payload_creates_one_alert_and_one_queued_run(app_and_client, valid_headers, firing_payload):
    client, session_factory = app_and_client

    # 1. First ingestion
    first = client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=firing_payload)
    assert first.status_code == 202
    assert first.json()["accepted"] == 1
    assert first.json()["duplicate"] == 0

    # 2. Replayed ingestion (Alertmanager retry)
    second = client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=firing_payload)
    assert second.status_code == 202
    assert second.json()["accepted"] == 0
    assert second.json()["duplicate"] == 1

    # Verify database counts
    async with session_factory() as session:
        alerts = (await session.execute(select(func.count(AlertRecordModel.id)))).scalar_one()
        outbox = (await session.execute(select(func.count(OutboxEventModel.event_id)))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        assert alerts == 1
        assert outbox == 0
        assert runs == 1


@pytest.mark.asyncio
async def test_resolved_payload_updates_alert(app_and_client, valid_headers, firing_payload, resolved_payload):
    client, session_factory = app_and_client

    # Ingest firing first
    client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=firing_payload)

    # Ingest resolved
    res = client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=resolved_payload)
    assert res.status_code == 202
    assert res.json()["resolved"] == 1

    async with session_factory() as session:
        alert = (await session.execute(select(AlertRecordModel))).scalar_one()
        assert alert.status == "RESOLVED"
        assert alert.ends_at is not None

        outbox_events = (await session.execute(select(OutboxEventModel))).scalars().all()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        assert len(outbox_events) == 0
        assert runs == 1


def test_invalid_bearer_token_returns_401(app_and_client, firing_payload):
    client, _ = app_and_client
    bad_headers = {"Authorization": "Bearer wrong-secret"}
    response = client.post("/api/v1/webhooks/alertmanager", headers=bad_headers, json=firing_payload)
    assert response.status_code == 401
    assert response.json()["type"] == "https://errors.aiops.dev/unauthorized"


def test_oversized_payload_returns_413(app_and_client, valid_headers):
    client, _ = app_and_client
    # Create oversized body > 1 MiB (1024 * 1024 + 1 bytes)
    huge_data = {"version": "4", "alerts": [], "padding": "x" * (1024 * 1024 + 10)}
    response = client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=huge_data)
    assert response.status_code == 413
    assert response.json()["type"] == "https://errors.aiops.dev/payload-too-large"
