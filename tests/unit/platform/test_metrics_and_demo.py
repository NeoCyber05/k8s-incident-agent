import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.apps.api import create_app
from aiops_its.platform_kernel.database import Base
from aiops_its.lab.log_streamer import LokiLogStreamer
from aiops_its.lab.catalog import LabCatalog
from aiops_its.lab.runner import default_lab_suites_path
from aiops_its.rca.log_profiles import default_log_profiles_path


@pytest.fixture
async def app_client():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app(factory)
    with TestClient(app) as client:
        yield client
    await engine.dispose()


def test_metrics_endpoint_returns_prometheus_format(app_client):
    # Hit an endpoint to produce metrics
    app_client.get("/api/v1/lab/suites")

    # Fetch Prometheus metrics
    resp = app_client.get("/metrics")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers["content-type"]
    text = resp.text
    assert "http_requests_total" in text
    assert 'service="aiops-its-api"' in text


def test_demo_service_status(app_client):
    resp = app_client.get("/api/v1/demo/service/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["service"] == "sample-service"
    assert "sample_service" in data
    assert "prometheus" in data


@pytest.mark.asyncio
async def test_loki_log_streamer_formats_and_streams_logs():
    catalog = LabCatalog.from_directory(default_lab_suites_path(), default_log_profiles_path())
    scenario = catalog.get_scenario("aiopslab", "misconfig_app_hotel_res")

    streamer = LokiLogStreamer(loki_url="http://localhost:9999")  # Intentionally offline Loki port
    receipt = await streamer.stream_scenario_logs(scenario, "staging", "test-run-123")

    # Even if Loki port 9999 is offline, streamer generates events gracefully
    assert receipt.streamed_count >= 3
    assert receipt.service == "hotel-geo-service"
    assert receipt.environment == "staging"
    assert receipt.log_type == "application_json"
    assert receipt.loki_pushed is False  # Offline port gracefully handled
