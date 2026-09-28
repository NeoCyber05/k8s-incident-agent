import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.apps.api import create_app
from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.config import settings
from aiops_its.rca.persistence import RcaRunModel
from aiops_its.lab.models import LabRunModel
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError


@pytest.fixture
async def lab_client_and_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    with TestClient(create_app(factory)) as client:
        yield client, factory
    await engine.dispose()


def test_lab_catalog_routes_are_public_and_private_fields_stay_private(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    suites = client.get("/api/v1/lab/suites")
    scenarios = client.get("/api/v1/lab/scenarios", params={"suite_id": "aiopslab"})

    assert suites.status_code == 200
    assert suites.json()["items"][0]["suite_id"] == "aiopslab"
    assert scenarios.status_code == 200
    payload = scenarios.json()
    assert payload["total"] == 5
    assert "expected_root_cause" not in str(payload)
    assert "fixture_observations" not in str(payload)


@pytest.mark.asyncio
async def test_start_lab_run_returns_public_receipt_and_persists_queued_lab_run(lab_client_and_factory) -> None:
    client, factory = lab_client_and_factory
    response = client.post(
        "/api/v1/lab/runs",
        json={
            "suite_id": "aiopslab",
            "scenario_id": "misconfig_app_hotel_res",
            "environment": "staging",
        },
    )

    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"run_id", "accepted", "execution_mode", "message"}
    assert body["accepted"] == 1
    assert body["execution_mode"] == "telemetry"
    assert "expected_root_cause" not in str(body)

    async with factory() as session:
        alerts = (await session.execute(select(AlertRecordModel))).scalars().all()
        rca_runs = (await session.execute(select(RcaRunModel))).scalars().all()
        run = (await session.execute(select(LabRunModel))).scalar_one()
    assert alerts == []
    assert rca_runs == []
    assert run.id == body["run_id"]
    assert run.state == "QUEUED"

    status_response = client.get(f"/api/v1/lab/runs/{body['run_id']}")
    assert status_response.status_code == 200
    assert status_response.json()["application_id"] == "hotel-reservation"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/demo/benchmark-scenarios"),
        ("post", "/api/v1/demo/simulate-benchmark"),
        ("post", "/api/v1/demo/simulate"),
    ],
)
def test_legacy_demo_routes_are_removed(lab_client_and_factory, method: str, path: str) -> None:
    client, _ = lab_client_and_factory
    assert getattr(client, method)(path).status_code == 404


def test_unknown_lab_suite_and_scenario_are_404(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    assert client.get("/api/v1/lab/scenarios", params={"suite_id": "missing"}).status_code == 404
    assert client.post(
        "/api/v1/lab/runs", json={"suite_id": "aiopslab", "scenario_id": "missing"}
    ).status_code == 404


def test_invalid_lab_run_request_has_explicit_validation_error(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    response = client.post("/api/v1/lab/runs", json={"suite_id": "aiopslab"})
    assert response.status_code == 422
    assert response.json()["invalid_params"]


def test_lab_readiness_reports_an_unreachable_runtime(lab_client_and_factory, monkeypatch) -> None:
    async def unavailable(self):
        raise AIOpsLabRuntimeError("runtime is unreachable", code="RUNTIME_UNREACHABLE")

    monkeypatch.setattr(AIOpsLabRuntimeClient, "readiness", unavailable)
    client, _ = lab_client_and_factory

    response = client.get("/api/v1/lab/readiness")

    assert response.status_code == 200
    assert response.json() == {
        "ready": False,
        "runtime": False,
        "kubernetes": False,
        "code": "RUNTIME_UNREACHABLE",
    }


@pytest.mark.parametrize("environment", ["prod west", "prod/us", "x" * 65])
def test_lab_run_rejects_unsafe_or_oversized_environment(
    lab_client_and_factory,
    environment: str,
) -> None:
    client, _ = lab_client_and_factory
    response = client.post(
        "/api/v1/lab/runs",
        json={
            "suite_id": "aiopslab",
            "scenario_id": "misconfig_app_hotel_res",
            "environment": environment,
        },
    )
    assert response.status_code == 422
    assert any(
        error["loc"][-1] == "environment"
        for error in response.json()["invalid_params"]
    )


def test_app_uses_configured_lab_suite_directory(tmp_path, monkeypatch) -> None:
    suite_dir = tmp_path / "suites"
    suite_dir.mkdir()
    (suite_dir / "custom.yaml").write_text(
        """
suite_id: custom
name: Custom Lab
description: Override catalogue.
scenarios:
  - scenario_id: telemetry_only
    public_metadata:
      name: Telemetry only
      application: Shop
      problem_id: custom-1
      service: checkout
      environment: test
      severity: warning
      description: Uses live telemetry.
      fault_type: high_latency
      phase: RCA
    execution_mode: telemetry
    signal_family: latency
    expected_root_cause: Private answer
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "LAB_SUITES_PATH", str(suite_dir))

    with TestClient(create_app()) as client:
        response = client.get("/api/v1/lab/suites")

    assert response.status_code == 200
    assert response.json() == {
        "items": [{
            "suite_id": "custom",
            "name": "Custom Lab",
            "description": "Override catalogue.",
            "scenario_count": 1,
        }],
        "total": 1,
    }


@pytest.mark.asyncio
async def test_manual_investigation_run_can_be_listed_and_recovered_by_operator(lab_client_and_factory) -> None:
    client, factory = lab_client_and_factory
    started = client.post(
        "/api/v1/lab/runs",
        json={"suite_id": "aiopslab", "scenario_id": "misconfig_app_hotel_res", "manual_investigation": True},
    )
    assert started.status_code == 202
    run_id = started.json()["run_id"]

    active = client.get("/api/v1/lab/runs", params={"active": "true"})
    assert active.status_code == 200
    assert [item["run_id"] for item in active.json()["items"]] == [run_id]
    assert active.json()["items"][0]["manual_investigation"] is True

    premature = client.post(f"/api/v1/lab/runs/{run_id}/recover")
    assert premature.status_code == 409

    async with factory() as session:
        model = await session.get(LabRunModel, run_id)
        model.state = "AWAITING_MANUAL_RECOVERY"
        await session.commit()

    recovered = client.post(f"/api/v1/lab/runs/{run_id}/recover")
    assert recovered.status_code == 202
    assert recovered.json()["recovery_requested"] is True
    assert client.post("/api/v1/lab/runs/missing/recover").status_code == 404
