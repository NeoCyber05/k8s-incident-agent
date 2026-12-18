"""HTTP-level tests for the Cloud/K8s lab API facade."""

from __future__ import annotations

import httpx
import pytest

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.lab.api import StartLabRunRequest
from k8s_incident_agent.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError


def test_ui_request_cannot_choose_runtime_url() -> None:
    """Pinned: StartLabRunRequest is strict/extra=forbid; runtime_url is not a field."""

    with pytest.raises(Exception):
        StartLabRunRequest(
            suite_id="aiopslab",
            scenario_id="misconfig_app_hotel_res",
            runtime_url="http://unregistered-host",
        )


@pytest.fixture
async def lab_client_and_factory(mongo_db):
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, mongo_db


async def test_legacy_readiness_response_shape_is_unchanged(lab_client_and_factory, monkeypatch) -> None:
    async def unavailable(self):
        raise AIOpsLabRuntimeError("runtime is unreachable", code="RUNTIME_UNREACHABLE")

    monkeypatch.setattr(AIOpsLabRuntimeClient, "readiness", unavailable)
    client, _ = lab_client_and_factory
    response = await client.get("/api/v1/lab/readiness")
    assert response.status_code == 200
    assert response.json() == {
        "ready": False,
        "runtime": False,
        "kubernetes": False,
        "code": "RUNTIME_UNREACHABLE",
    }


@pytest.mark.asyncio
async def test_same_idempotency_key_returns_the_same_receipt(lab_client_and_factory) -> None:
    client, db = lab_client_and_factory
    payload = {
        "suite_id": "aiopslab",
        "scenario_id": "misconfig_app_hotel_res",
        "idempotency_key": "demo-run-1",
    }

    first = await client.post("/api/v1/lab/runs", json=payload)
    second = await client.post("/api/v1/lab/runs", json=payload)

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["run_id"] == second.json()["run_id"]

    assert await db.lab_runs.count_documents({}) == 1


@pytest.mark.asyncio
async def test_reused_idempotency_key_with_a_different_payload_is_409(lab_client_and_factory) -> None:
    client, _ = lab_client_and_factory
    first = await client.post(
        "/api/v1/lab/runs",
        json={
            "suite_id": "aiopslab",
            "scenario_id": "misconfig_app_hotel_res",
            "idempotency_key": "demo-run-2",
        },
    )
    assert first.status_code == 202

    second = await client.post(
        "/api/v1/lab/runs",
        json={
            "suite_id": "aiopslab",
            "scenario_id": "misconfig_app_hotel_res",
            "idempotency_key": "demo-run-2",
            "environment": "staging",
        },
    )
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_fixture_mode_scenario_still_ingests_through_the_alert_pipeline(
    lab_client_and_factory,
) -> None:
    client, _ = lab_client_and_factory
    response = await client.post(
        "/api/v1/lab/runs",
        json={"suite_id": "aiopslab", "scenario_id": "revoke_auth_mongodb"},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["execution_mode"] == "fixture"
    assert body["accepted"] == 1
