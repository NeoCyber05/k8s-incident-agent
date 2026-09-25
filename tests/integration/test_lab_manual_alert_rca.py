from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.apps.api import create_app
from aiops_its.lab.models import LabRun, LabRunState
from aiops_its.lab.repository import LabRunRepository
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.persistence import RcaRunModel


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
async def client_and_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    with TestClient(create_app(session_factory=factory)) as client:
        yield client, factory
    await engine.dispose()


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
    async with factory() as session:
        alerts = (await session.execute(select(func.count(AlertRecordModel.id)))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
    return alerts, runs


@pytest.mark.asyncio
async def test_alert_owned_by_manual_lab_run_does_not_start_automatic_rca(client_and_factory) -> None:
    client, factory = client_and_factory
    await _create_run(factory, manual=True)

    response = client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-manual"))
    assert response.status_code == 202

    assert await _counts(factory) == (1, 0)


@pytest.mark.asyncio
async def test_refiring_alert_during_manual_lab_run_does_not_start_automatic_rca(client_and_factory) -> None:
    client, factory = client_and_factory
    client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-refire"))
    client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-refire", status="resolved"))
    await _create_run(factory, manual=True)

    client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-refire"))

    assert await _counts(factory) == (1, 1)


@pytest.mark.asyncio
async def test_automatic_lab_run_still_starts_rca(client_and_factory) -> None:
    client, factory = client_and_factory
    await _create_run(factory, manual=False)

    client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-auto"))

    assert await _counts(factory) == (1, 1)


@pytest.mark.asyncio
async def test_manual_lab_run_only_suppresses_rca_for_its_own_application(client_and_factory) -> None:
    client, factory = client_and_factory
    await _create_run(factory, manual=True)

    client.post("/api/v1/webhooks/alertmanager", headers=HEADERS, json=firing("fp-other", "social-network"))

    assert await _counts(factory) == (1, 1)
