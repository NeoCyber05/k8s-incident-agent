from pathlib import Path

import httpx
import pytest
import yaml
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
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await engine.dispose()


COMPOSE_PATH = Path(__file__).resolve().parents[3] / "infra" / "local" / "compose.yaml"


def _compose_services() -> dict:
    document = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    return document["services"]


def env_names(service: dict) -> set[str]:
    environment = service.get("environment") or []
    if isinstance(environment, dict):
        return set(environment)
    names: set[str] = set()
    for item in environment:
        names.add(str(item).split("=", 1)[0].strip())
    return names


def test_action_runner_and_worker_compose_boundaries():
    services = _compose_services()
    assert services["aiops-its-action-runner"]["expose"] == ["8020"]
    assert "ports" not in services["aiops-its-action-runner"]
    assert services["aiops-its-action-worker"]["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert "ACTION_RUNNER_TOKEN" in env_names(services["aiops-its-action-runner"])
    assert "ACTIONS_OPERATOR_TOKEN" not in env_names(services["aiops-its-action-runner"])
    assert "ACTIONS_OPERATOR_TOKEN" in env_names(services["aiops-its-api"])
    assert "ACTION_RUNNER_TOKEN" not in env_names(services["aiops-its-api"])
    assert "KUBECONFIG" not in env_names(services["aiops-its-action-worker"])
    assert "ACTION_RUNNER_URL" in env_names(services["aiops-its-action-worker"])


@pytest.mark.asyncio
async def test_metrics_endpoint_returns_prometheus_format(app_client):
    await app_client.get("/api/v1/lab/suites")
    resp = await app_client.get("/metrics")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers["content-type"]
    text = resp.text
    assert "http_requests_total" in text
    assert 'service="aiops-its-api"' in text


@pytest.mark.asyncio
async def test_demo_service_status(app_client):
    resp = await app_client.get("/api/v1/demo/service/status")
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
