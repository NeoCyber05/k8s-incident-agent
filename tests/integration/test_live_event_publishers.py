import json
from pathlib import Path

import httpx
import pytest

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.platform_kernel.config import settings


@pytest.fixture
async def client_and_db(mongo_db):
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, mongo_db


async def test_new_alert_publishes_incident_and_rca_events_at_ingestion(client_and_db):
    client, db = client_and_db
    payload = json.loads((Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json").read_text("utf-8"))

    response = await client.post(
        "/api/v1/webhooks/alertmanager",
        headers={"Authorization": f"Bearer {settings.WEBHOOK_SECRET}"},
        json=payload,
    )

    assert response.status_code == 202
    # Live UI events are written to the outbox the change-stream relay tails.
    events = [(doc["topic"].removeprefix("live."), doc["payload"]) async for doc in db.outbox_events.find({})]
    names = [name for name, _ in events]
    assert "incident.updated" in names
    assert "rca.updated" in names
    incident_payload = next(p for n, p in events if n == "incident.updated")
    assert incident_payload["incident_id"]
