import pytest
from fastapi.testclient import TestClient

from k8s_incident_agent.aiopslab_runtime.app import create_app


@pytest.fixture
def client():
    app = create_app(reconcile_on_startup=False, start_background_loop=False)
    with TestClient(app) as test_client:
        yield test_client


def test_readiness_endpoint(client):
    response = client.get("/runtime/readiness")
    assert response.status_code == 200
    data = response.json()
    assert "ready" in data
    assert "fleet" in data
    assert "runtime" in data


def test_list_applications_returns_bounded_status(client):
    response = client.get("/runtime/applications")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) >= 2
    item = items[0]
    assert set(item) == {
        "application_id",
        "cluster",
        "namespace",
        "state",
        "reason_code",
        "checked_at",
        "telemetry_observed_at",
        "workloads",
        "endpoints",
    }
    assert "secret" not in response.text.casefold()


def test_get_application_by_id(client):
    response = client.get("/runtime/applications/hotel-reservation")
    assert response.status_code == 200
    data = response.json()
    assert data["application_id"] == "hotel-reservation"

    response_missing = client.get("/runtime/applications/unknown-app")
    assert response_missing.status_code == 404


def test_reconcile_application_endpoint(client):
    response = client.post("/runtime/applications/hotel-reservation/reconcile")
    assert response.status_code == 200
    data = response.json()
    assert data["application_id"] == "hotel-reservation"


def test_legacy_runs_compat_endpoints(client):
    res = client.post("/runtime/runs", json={"problem_id": "hotel_reservation_service_error"})
    assert res.status_code in (200, 201)
    run_id = res.json()["run_id"]

    res_get = client.get(f"/runtime/runs/{run_id}")
    assert res_get.status_code == 200

    res_rec = client.post(f"/runtime/runs/{run_id}/recover")
    assert res_rec.status_code == 200

    res_can = client.post(f"/runtime/runs/{run_id}/cancel")
    assert res_can.status_code == 200
