"""Task 7: HTTP-level tests for the Cloud/IoT lab API facade.

These exercise ``lab/api.py`` end to end through a real ``TestClient`` against
the real, configured lab/application catalogs -- only the network edges
(AIOpsLab runtime, Prometheus) are faked out, so the actual catalog lookup,
target resolution, idempotency, and typed-response-building code paths run
for real.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from aiops_its.apps.api import create_app
from aiops_its.lab.api import StartLabRunRequest
from aiops_its.lab.domain import CheckResult
from aiops_its.lab.models import LabRunModel
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from aiops_its.platform_kernel.config import settings
from aiops_its.telemetry.prometheus import PrometheusClient


def test_ui_request_cannot_choose_runtime_url() -> None:
    """Pinned: StartLabRunRequest is strict/extra=forbid; runtime_url is not a field."""

    with pytest.raises(Exception):
        StartLabRunRequest(
            suite_id="iot-demo",
            scenario_id="collector_gap",
            runtime_url="http://unregistered-host",
        )


@pytest.fixture
async def lab_client_and_factory(mongo_session_factory):
    factory = mongo_session_factory
    with TestClient(create_app(factory)) as client:
        yield client, factory


async def _always_ready_http_check(*args: Any, **kwargs: Any) -> CheckResult:
    return CheckResult(key=kwargs.get("key", "ok"), met=True, message="ok")


def _make_targets(payload: list[dict[str, Any]]):
    async def fake_targets(self) -> list[dict[str, Any]]:
        return payload

    return fake_targets


def _targets_payload(*, its_devices_up: bool = True, rca_worker_up: bool = True) -> list[dict[str, Any]]:
    targets: list[dict[str, Any]] = []
    if its_devices_up is not None:
        targets.append({"labels": {"job": "its-devices"}, "health": "up" if its_devices_up else "down"})
    if rca_worker_up is not None:
        targets.append(
            {"labels": {"job": "aiops-its-rca-worker"}, "health": "up" if rca_worker_up else "down"}
        )
    return targets


# ---------------------------------------------------------------------------
# GET /api/v1/lab/readiness?domain=iot&suite_id=...&scenario_id=...
# ---------------------------------------------------------------------------


def test_iot_readiness_is_runnable_even_when_the_cloud_runtime_and_kubernetes_are_down(
    lab_client_and_factory, monkeypatch
) -> None:
    async def cloud_runtime_down(self):
        raise AIOpsLabRuntimeError("runtime is unreachable", code="RUNTIME_UNREACHABLE")

    monkeypatch.setattr(AIOpsLabRuntimeClient, "readiness", cloud_runtime_down)
    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", _always_ready_http_check)
    monkeypatch.setattr(PrometheusClient, "targets", _make_targets(_targets_payload()))

    client, _ = lab_client_and_factory
    response = client.get(
        "/api/v1/lab/readiness",
        params={"domain": "iot", "suite_id": "iot-demo", "scenario_id": "camera_stream_hang"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert {check["key"] for check in body["checks"]} >= {
        "iot_target_resolved",
        "prometheus_ready",
        "alertmanager_ready",
    }
    # No AIOpsLab/Kubernetes check is ever reported for an IoT scenario.
    assert not any(check["key"] in {"aiopslab_runtime_reachable", "kubernetes_reachable"} for check in body["checks"])


def test_iot_readiness_reports_missing_or_capability_mismatched_target(
    lab_client_and_factory, monkeypatch
) -> None:
    monkeypatch.setattr("aiops_its.lab.readiness.resolve_iot_target", lambda scenario, topology: None)
    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", _always_ready_http_check)
    monkeypatch.setattr(PrometheusClient, "targets", _make_targets(_targets_payload()))

    client, _ = lab_client_and_factory
    response = client.get(
        "/api/v1/lab/readiness",
        params={"domain": "iot", "suite_id": "iot-demo", "scenario_id": "camera_stream_hang"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is False
    target_check = next(check for check in body["checks"] if check["key"] == "iot_target_resolved")
    assert target_check["met"] is False


def test_iot_readiness_reports_stale_collector_as_unmet(lab_client_and_factory, monkeypatch) -> None:
    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", _always_ready_http_check)
    # its-devices scrape job is absent entirely: the collector cannot be verified up.
    monkeypatch.setattr(PrometheusClient, "targets", _make_targets(_targets_payload(its_devices_up=None)))

    client, _ = lab_client_and_factory
    response = client.get(
        "/api/v1/lab/readiness",
        params={"domain": "iot", "suite_id": "iot-demo", "scenario_id": "camera_stream_hang"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is False
    scrape_check = next(check for check in body["checks"] if check["key"] == "scrape_job_its-devices")
    assert scrape_check["met"] is False


def test_iot_readiness_reports_unreachable_real_source_as_unmet(lab_client_and_factory, monkeypatch) -> None:
    async def alertmanager_unreachable(url, *, key, label):
        if key == "alertmanager_ready":
            return CheckResult(key=key, met=False, message=f"{label} is unreachable")
        return CheckResult(key=key, met=True, message="ok")

    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", alertmanager_unreachable)
    monkeypatch.setattr(PrometheusClient, "targets", _make_targets(_targets_payload()))

    client, _ = lab_client_and_factory
    response = client.get(
        "/api/v1/lab/readiness",
        params={"domain": "iot", "suite_id": "iot-demo", "scenario_id": "collector_gap"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is False
    alertmanager_check = next(check for check in body["checks"] if check["key"] == "alertmanager_ready")
    assert alertmanager_check["met"] is False


def test_readiness_requires_suite_and_scenario_together(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    assert client.get("/api/v1/lab/readiness", params={"suite_id": "iot-demo"}).status_code == 422
    assert client.get("/api/v1/lab/readiness", params={"scenario_id": "collector_gap"}).status_code == 422


def test_readiness_rejects_domain_mismatch(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    response = client.get(
        "/api/v1/lab/readiness",
        params={"domain": "cloud", "suite_id": "iot-demo", "scenario_id": "collector_gap"},
    )
    assert response.status_code == 422


def test_readiness_never_leaks_simulator_token_or_url(lab_client_and_factory, monkeypatch) -> None:
    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", _always_ready_http_check)
    monkeypatch.setattr(PrometheusClient, "targets", _make_targets(_targets_payload()))
    monkeypatch.setattr(settings, "ITS_SIMULATOR_URL", "http://super-secret-simulator-host:9106")

    client, _ = lab_client_and_factory
    response = client.get(
        "/api/v1/lab/readiness",
        params={"domain": "iot", "suite_id": "iot-demo", "scenario_id": "collector_gap"},
    )
    assert response.status_code == 200
    raw = response.text
    assert "super-secret-simulator-host" not in raw
    assert "token" not in raw.lower()


def test_legacy_readiness_response_shape_is_unchanged(lab_client_and_factory, monkeypatch) -> None:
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


# ---------------------------------------------------------------------------
# POST /api/v1/lab/runs (IoT domain + idempotency)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_iot_run_is_queued_and_run_detail_has_typed_progress_and_observations(
    lab_client_and_factory,
) -> None:
    client, factory = lab_client_and_factory
    response = client.post(
        "/api/v1/lab/runs",
        json={"suite_id": "iot-demo", "scenario_id": "collector_gap", "hold_for_demo": True},
    )

    assert response.status_code == 202
    run_id = response.json()["run_id"]

    async with factory() as session:
        model = (await session.execute(select(LabRunModel))).scalar_one()
    assert model.id == run_id
    assert model.domain == "iot"
    assert model.runtime_kind == "its_simulator"
    assert model.target_kind == "collector"
    assert model.hold_for_demo is True

    detail = client.get(f"/api/v1/lab/runs/{run_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["domain"] == "iot"
    assert {event["key"] for event in body["progress"]} == {
        "baseline_verified",
        "fault_injected",
        "alert_detected",
        "rca_completed",
        "recovery_requested",
        "recovery_verified",
    }
    assert body["observations"] == {"baseline": None, "current": None, "recovery": []}
    # No simulator internals ever reach the browser-safe DTO.
    raw = detail.text
    assert "token" not in raw.lower()
    assert settings.ITS_SIMULATOR_URL not in raw


@pytest.mark.asyncio
async def test_same_idempotency_key_returns_the_same_receipt(lab_client_and_factory) -> None:
    client, factory = lab_client_and_factory
    payload = {
        "suite_id": "iot-demo",
        "scenario_id": "collector_gap",
        "idempotency_key": "demo-run-1",
    }

    first = client.post("/api/v1/lab/runs", json=payload)
    second = client.post("/api/v1/lab/runs", json=payload)

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["run_id"] == second.json()["run_id"]

    async with factory() as session:
        rows = (await session.execute(select(LabRunModel))).scalars().all()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_reused_idempotency_key_with_a_different_payload_is_409(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    first = client.post(
        "/api/v1/lab/runs",
        json={
            "suite_id": "iot-demo",
            "scenario_id": "collector_gap",
            "idempotency_key": "demo-run-2",
        },
    )
    assert first.status_code == 202

    second = client.post(
        "/api/v1/lab/runs",
        json={
            "suite_id": "iot-demo",
            "scenario_id": "collector_gap",
            "idempotency_key": "demo-run-2",
            "environment": "staging",
        },
    )
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_concurrent_iot_runs_without_idempotency_key_conflict_with_a_reason(
    lab_client_and_factory,
) -> None:
    client, _ = lab_client_and_factory
    first = client.post("/api/v1/lab/runs", json={"suite_id": "iot-demo", "scenario_id": "collector_gap"})
    assert first.status_code == 202

    second = client.post("/api/v1/lab/runs", json={"suite_id": "iot-demo", "scenario_id": "collector_gap"})
    assert second.status_code == 409
    assert second.json()["detail"]


@pytest.mark.asyncio
async def test_iot_run_with_unresolvable_target_is_rejected(lab_client_and_factory, monkeypatch) -> None:
    monkeypatch.setattr("aiops_its.lab.runner.resolve_iot_target", lambda scenario, topology: None)

    client, _ = lab_client_and_factory
    response = client.post(
        "/api/v1/lab/runs", json={"suite_id": "iot-demo", "scenario_id": "camera_stream_hang"}
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_active_runs_can_be_filtered_by_domain(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    cloud = client.post(
        "/api/v1/lab/runs",
        json={"suite_id": "aiopslab", "scenario_id": "misconfig_app_hotel_res"},
    )
    iot = client.post("/api/v1/lab/runs", json={"suite_id": "iot-demo", "scenario_id": "collector_gap"})
    assert cloud.status_code == 202
    assert iot.status_code == 202

    only_iot = client.get("/api/v1/lab/runs", params={"active": "true", "domain": "iot"})
    assert only_iot.status_code == 200
    assert [item["run_id"] for item in only_iot.json()["items"]] == [iot.json()["run_id"]]

    only_cloud = client.get("/api/v1/lab/runs", params={"active": "true", "domain": "cloud"})
    assert [item["run_id"] for item in only_cloud.json()["items"]] == [cloud.json()["run_id"]]

    both = client.get("/api/v1/lab/runs", params={"active": "true"})
    assert {item["run_id"] for item in both.json()["items"]} == {cloud.json()["run_id"], iot.json()["run_id"]}


# ---------------------------------------------------------------------------
# Regression: the original fixture-mode demo path still works unchanged.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fixture_mode_scenario_still_ingests_through_the_alert_pipeline(
    lab_client_and_factory,
) -> None:
    client, _ = lab_client_and_factory
    response = client.post(
        "/api/v1/lab/runs",
        json={"suite_id": "aiopslab", "scenario_id": "revoke_auth_mongodb"},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["execution_mode"] == "fixture"
    assert body["accepted"] == 1
