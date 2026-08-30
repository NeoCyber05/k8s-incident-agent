import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from sample_service.app import create_app
from sample_service.metrics import MetricsTracker


@pytest.fixture
def prometheus_registry():
    return CollectorRegistry(auto_describe=True)


@pytest.fixture
def metrics_tracker(prometheus_registry):
    return MetricsTracker(registry=prometheus_registry)


@pytest.fixture
def client(metrics_tracker):
    app = create_app(metrics_tracker=metrics_tracker)
    with TestClient(app) as client:
        yield client


def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["service"] == "sample-service"


def test_normal_work_request(client, prometheus_registry):
    response = client.get("/work")
    assert response.status_code == 200
    samples = prometheus_registry.get_sample_value(
        "http_requests_total", {"service": "sample-service", "status": "200"}
    )
    assert samples == 1


def test_failure_mode_increments_error_metric(client, prometheus_registry):
    # Enable high_error mode
    response = client.post("/demo/failure-mode", json={"mode": "high_error", "enabled": True})
    assert response.status_code == 200
    assert response.json()["current_mode"] == "high_error"

    # Work should now fail with 500
    work_resp = client.get("/work")
    assert work_resp.status_code == 500
    assert "error" in work_resp.json()

    samples = prometheus_registry.get_sample_value(
        "http_requests_total", {"service": "sample-service", "status": "500"}
    )
    assert samples == 1

    # Reset mode
    reset_resp = client.post("/demo/failure-mode", json={"mode": "normal", "enabled": True})
    assert reset_resp.status_code == 200
    assert reset_resp.json()["current_mode"] == "normal"


def test_failure_mode_high_latency(client, prometheus_registry):
    response = client.post("/demo/failure-mode", json={"mode": "high_latency", "enabled": True})
    assert response.status_code == 200
    assert response.json()["current_mode"] == "high_latency"

    work_resp = client.get("/work")
    assert work_resp.status_code == 200

    # Verify duration bucket is recorded
    count = prometheus_registry.get_sample_value(
        "http_request_duration_seconds_count", {"service": "sample-service", "status": "200"}
    )
    assert count == 1

    # Reset mode
    client.post("/demo/failure-mode", json={"mode": "normal", "enabled": True})


def test_invalid_failure_mode_returns_problem_details(client):
    response = client.post("/demo/failure-mode", json={"mode": "invalid_mode", "enabled": True})
    assert response.status_code == 422
    data = response.json()
    assert data["type"] == "about:blank" or "detail" in data or "title" in data
