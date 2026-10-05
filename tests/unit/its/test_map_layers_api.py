from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import compute_alert_content_hash
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.its.api import its_router
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base, get_db_session


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    app = FastAPI()
    app.include_router(its_router)
    return TestClient(app)


def test_corridors_endpoint_returns_known_sites_only(client):
    body = client.get("/api/v1/its/corridors").json()
    assert body["corridors"], "expected configured corridors"
    for corridor in body["corridors"]:
        assert len(corridor["sites"]) >= 2
        assert all(isinstance(site, str) for site in corridor["sites"])


def test_heatmap_rejects_out_of_range_window(client):
    assert client.get("/api/v1/its/heatmap?hours=0").status_code == 422
    assert client.get("/api/v1/its/heatmap?hours=10000").status_code == 422


def test_corridors_hidden_when_module_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    assert client.get("/api/v1/its/corridors").status_code == 404


def test_heatmap_hidden_when_module_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    assert client.get("/api/v1/its/heatmap").status_code == 404


@pytest.fixture
def db_client(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def create() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(create())
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session():
        async with factory() as db:
            yield db

    def make_alert(suffix: str, device_id: str) -> AlertRecordModel:
        labels = {"domain": "its", "device_id": device_id}
        return AlertRecordModel(
            id=f"alert-{suffix}",
            fingerprint=f"fp-{suffix}",
            alert_name="its_device_offline",
            service="its",
            environment="test",
            severity="critical",
            status="firing",
            starts_at=datetime.now(timezone.utc) - timedelta(hours=1),
            labels=labels,
            annotations={},
            content_hash=compute_alert_content_hash(
                severity="critical", service="its", environment="test", labels=labels, annotations={}
            ),
        )

    async def seed() -> None:
        async with factory() as db:
            db.add(make_alert("1", "CAM-01"))
            db.add(make_alert("2", "CAM-01"))
            await db.commit()

    asyncio.run(seed())

    app = FastAPI()
    app.include_router(its_router)
    app.dependency_overrides[get_db_session] = session
    yield TestClient(app)
    asyncio.run(engine.dispose())


def test_heatmap_returns_alert_counts_per_node(db_client):
    body = db_client.get("/api/v1/its/heatmap?hours=24").json()
    assert body["window_hours"] == 24
    points = body["points"]
    assert points, "expected at least one heatmap point"
    assert points[0]["node_id"] == "CAM-01"
    assert points[0]["count"] == 2
