import json
from pathlib import Path

import httpx
import pytest

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.platform_kernel.config import settings

# Live UI notifications share outbox_events; only non-live topics are domain events.
DOMAIN_EVENTS = {"topic": {"$not": {"$regex": r"^live\."}}}


@pytest.fixture
async def app_and_client(mongo_db):
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, mongo_db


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


async def test_retried_firing_payload_creates_one_alert_and_one_queued_run(app_and_client, valid_headers, firing_payload):
    client, db = app_and_client

    # 1. First ingestion
    first = await client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=firing_payload)
    assert first.status_code == 202
    assert first.json()["accepted"] == 1
    assert first.json()["duplicate"] == 0

    # 2. Replayed ingestion (Alertmanager retry)
    second = await client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=firing_payload)
    assert second.status_code == 202
    assert second.json()["accepted"] == 0
    assert second.json()["duplicate"] == 1

    assert await db.alerts.count_documents({}) == 1
    assert await db.outbox_events.count_documents(DOMAIN_EVENTS) == 0
    assert await db.rca_runs.count_documents({}) == 1


async def test_resolved_payload_updates_alert(app_and_client, valid_headers, firing_payload, resolved_payload):
    client, db = app_and_client

    await client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=firing_payload)

    res = await client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=resolved_payload)
    assert res.status_code == 202
    assert res.json()["resolved"] == 1

    alerts = await db.alerts.find({}).to_list(None)
    assert len(alerts) == 1
    assert alerts[0]["status"] == "RESOLVED"
    assert alerts[0]["ends_at"] is not None
    assert await db.outbox_events.count_documents(DOMAIN_EVENTS) == 0
    assert await db.rca_runs.count_documents({}) == 1


async def test_invalid_bearer_token_returns_401(app_and_client, firing_payload):
    client, _ = app_and_client
    bad_headers = {"Authorization": "Bearer wrong-secret"}
    response = await client.post("/api/v1/webhooks/alertmanager", headers=bad_headers, json=firing_payload)
    assert response.status_code == 401
    assert response.json()["type"] == "https://errors.aiops.dev/unauthorized"


async def test_oversized_payload_returns_413(app_and_client, valid_headers):
    client, _ = app_and_client
    # Create oversized body > 1 MiB (1024 * 1024 + 1 bytes)
    huge_data = {"version": "4", "alerts": [], "padding": "x" * (1024 * 1024 + 10)}
    response = await client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=huge_data)
    assert response.status_code == 413
    assert response.json()["type"] == "https://errors.aiops.dev/payload-too-large"
