from datetime import datetime, timezone
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.apps.api import create_app
from aiops_its.platform_kernel import live_events
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base


@pytest.fixture
async def client_and_events():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    events = []
    with TestClient(create_app(session_factory=factory)) as client:
        live_events.set_local_dispatch(lambda event, payload: events.append((event, payload)))
        yield client, events
    live_events.set_local_dispatch(None)
    await engine.dispose()


def test_new_alert_publishes_incident_and_rca_events_at_ingestion(client_and_events):
    client, events = client_and_events
    payload = json.loads((Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json").read_text("utf-8"))

    response = client.post(
        "/api/v1/webhooks/alertmanager",
        headers={"Authorization": f"Bearer {settings.WEBHOOK_SECRET}"},
        json=payload,
    )

    assert response.status_code == 202
    names = [name for name, _ in events]
    assert "incident.updated" in names
    assert "rca.updated" in names
    incident_payload = next(p for n, p in events if n == "incident.updated")
    assert incident_payload["incident_id"]
