"""Unit tests for AIOpsLab Runtime Experiment REST API endpoints."""

from __future__ import annotations

import httpx
import pytest

from k8s_incident_agent.aiopslab_runtime.app import create_app
from k8s_incident_agent.aiopslab_runtime.experiment_manager import ExperimentManager
from k8s_incident_agent.aiopslab_runtime.session_store import SessionReceiptStore


class DummyFleet:
    def is_ready(self) -> bool:
        return True


@pytest.fixture
def app():
    store = SessionReceiptStore(in_memory=True)
    manager = ExperimentManager(
        store=store,
        fleet=DummyFleet(),
    )
    return create_app(
        reconcile_on_startup=False,
        start_background_loop=False,
        experiment_manager=manager,
        session_store=store,
    )


@pytest.mark.asyncio
async def test_experiment_endpoints_lifecycle(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Create experiment
        create_payload = {
            "lab_run_id": "run-api-1",
            "application_id": "hotel-reservation",
            "problem_id": "misconfig_app_hotel_res-detection-1",
            "ttl_seconds": 60,
        }
        res = await client.post("/runtime/experiments", json=create_payload)
        assert res.status_code == 201
        data = res.json()
        assert data["lab_run_id"] == "run-api-1"
        assert data["application_id"] == "hotel-reservation"
        assert data["phase"] == "FAULT_ACTIVE"

        # 2. Duplicate start returns same receipt (idempotent)
        res_dup = await client.post("/runtime/experiments", json=create_payload)
        assert res_dup.status_code == 201
        assert res_dup.json()["lab_run_id"] == "run-api-1"

        # 3. Second run on same namespace while lease active -> 409 Conflict
        second_payload = {
            "lab_run_id": "run-api-2",
            "application_id": "hotel-reservation",
            "problem_id": "misconfig_app_hotel_res-detection-1",
            "ttl_seconds": 60,
        }
        res_conflict = await client.post("/runtime/experiments", json=second_payload)
        assert res_conflict.status_code == 409
        assert res_conflict.json()["detail"]["code"] == "SESSION_LEASE_CONFLICT"

        # 4. Get experiment details
        res_get = await client.get("/runtime/experiments/run-api-1")
        assert res_get.status_code == 200
        assert res_get.json()["lab_run_id"] == "run-api-1"

        # 5. Get missing experiment -> 404
        res_missing = await client.get("/runtime/experiments/non-existent")
        assert res_missing.status_code == 404

        # 6. Cancel experiment
        res_cancel = await client.post("/runtime/experiments/run-api-1/cancel")
        assert res_cancel.status_code == 200
        assert res_cancel.json()["phase"] == "CANCELLED"

        # 7. Start second run now succeeds after release
        res_second = await client.post("/runtime/experiments", json=second_payload)
        assert res_second.status_code == 201

        # 8. Recover second run
        res_recover = await client.post("/runtime/experiments/run-api-2/recover")
        assert res_recover.status_code == 200
        assert res_recover.json()["phase"] == "RECOVERED"


@pytest.mark.asyncio
async def test_legacy_runs_adapter(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Start legacy run
        res = await client.post("/runtime/runs", json={"problem_id": "misconfig_app_hotel_res-detection-1"})
        assert res.status_code == 201
        run_id = res.json()["run_id"]

        # Get legacy run
        res_get = await client.get(f"/runtime/runs/{run_id}")
        assert res_get.status_code == 200

        # Recover legacy run
        res_recover = await client.post(f"/runtime/runs/{run_id}/recover")
        assert res_recover.status_code == 200
