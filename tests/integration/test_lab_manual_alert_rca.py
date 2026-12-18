from datetime import datetime, timezone

import pytest
import httpx

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.lab.models import LabRun, LabRunState
from k8s_incident_agent.lab.repository import LabRunRepository
from k8s_incident_agent.platform_kernel.config import settings


HEADERS = {"Authorization": f"Bearer {settings.WEBHOOK_SECRET}", "Content-Type": "application/json"}


def firing(fingerprint: str, application: str = "hotel-reservation", status: str = "firing") -> dict:
    return {
        "status": status,
        "alerts": [{
            "status": status,
            "fingerprint": fingerprint,
            "labels": {
                "alertname": "AIOpsLabHighErrorRatio", "service": "geo", "severity": "critical",
                "environment": "production", "application": application,
                "namespace": f"test-{application}", "telemetry_source": "aiopslab-cluster",
            },
            "annotations": {"summary": "errors"},
            "startsAt": datetime.now(timezone.utc).isoformat(),
            "endsAt": datetime.now(timezone.utc).isoformat() if status == "resolved" else "0001-01-01T00:00:00Z",
        }],
    }


@pytest.fixture
async def client_and_factory(mongo_db, mongo_session_factory):
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, mongo_session_factory


async def _create_run(factory, *, manual: bool) -> None:
    run = LabRun.create(
        suite_id="aiopslab", scenario_id="hotel", application_id="hotel-reservation",
        problem_id="p", namespace="test-hotel-reservation", telemetry_source="aiopslab-cluster",
        environment="production", execution_mode="telemetry", manual_investigation=manual,
    )
    run.state = LabRunState.OBSERVING
    async with factory() as session:
        await LabRunRepository(session).create(run)


async def _counts(factory) -> tuple[int, int]:
    async with factory() as db:
        return await db.alerts.count_documents({}), await db.rca_runs.count_documents({})


@pytest.mark.asyncio
async def test_alert_owned_by_manual_lab_run_does_not_start_automatic_rca(client_and_factory) -> None:
    client, factory = client_and_factory
    await _create_run(factory, manual=True)

    response = (await client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-manual")))
    assert response.status_code == 202

    assert await _counts(factory) == (1, 0)


@pytest.mark.asyncio
async def test_refiring_alert_during_manual_lab_run_does_not_start_automatic_rca(client_and_factory) -> None:
    client, factory = client_and_factory
    (await client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-refire")))
    (await client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-refire", status="resolved")))
    await _create_run(factory, manual=True)

    (await client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-refire")))

    assert await _counts(factory) == (1, 1)


@pytest.mark.asyncio
async def test_automatic_lab_run_still_starts_rca(client_and_factory) -> None:
    client, factory = client_and_factory
    await _create_run(factory, manual=False)

    (await client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-auto")))

    assert await _counts(factory) == (1, 1)


@pytest.mark.asyncio
async def test_manual_lab_run_only_suppresses_rca_for_its_own_application(client_and_factory) -> None:
    client, factory = client_and_factory
    await _create_run(factory, manual=True)

    (await client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-other", "social-network")))

    assert await _counts(factory) == (1, 1)
