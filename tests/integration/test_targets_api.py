"""Integration tests for Targets API routes."""

from __future__ import annotations

from unittest.mock import AsyncMock
import pytest
from fastapi.testclient import TestClient

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.targets.client import TargetRuntimeClient
from k8s_incident_agent.targets.resolver import OperationalTargetResolver


@pytest.fixture
def targets_client():
    app = create_app()
    mock_client = AsyncMock(spec=TargetRuntimeClient)
    mock_client.list_applications.return_value = [
        {
            "application_id": "hotel-reservation",
            "state": "READY",
            "checked_at": "2026-09-14T00:00:00Z",
            "workloads": [{"name": "frontend", "ready": True}],
            "endpoints": [{"name": "frontend", "ready": True}],
        },
        {
            "application_id": "social-network",
            "state": "READY",
            "checked_at": "2026-09-14T00:00:00Z",
            "workloads": [{"name": "nginx", "ready": True}],
            "endpoints": [{"name": "nginx", "ready": True}],
        },
    ]
    mock_client.get_application.side_effect = lambda app_id: {
        "application_id": app_id,
        "namespace": f"test-{app_id}",
        "state": "READY",
        "checked_at": "2026-09-14T00:00:00Z",
        "target_generation": f"gen-{app_id}-1",
        "workloads": [{"name": "frontend", "ready": True}],
        "endpoints": [{"name": "frontend", "ready": True}],
    }
    app.state.target_resolver = OperationalTargetResolver(
        catalog=app.state.application_catalog,
        runtime_client=mock_client,
    )
    with TestClient(app) as client:
        yield client


def test_list_targets_returns_registered_targets(targets_client):
    response = targets_client.get("/api/v1/targets")
    assert response.status_code == 200
    targets = response.json()
    assert isinstance(targets, list)
    assert len(targets) >= 2
    app_ids = [t["application_id"] for t in targets]
    assert "hotel-reservation" in app_ids
    assert "social-network" in app_ids
    for t in targets:
        assert "target_id" in t
        assert "namespace" in t
        assert "observed_state" in t


def test_get_target_by_id_returns_full_context(targets_client):
    response = targets_client.get("/api/v1/targets/hotel-reservation")
    assert response.status_code == 200
    context = response.json()
    assert context["target_id"] == "hotel-reservation"
    assert context["application_id"] == "hotel-reservation"
    assert context["namespace"] == "test-hotel-reservation"
    assert context["cluster"] == "kind-kind"
    assert "http://127.0.0.1:32010" in context["frontend_url"]
    assert context["observed_state"] == "READY"
    assert context["target_generation"] == "gen-hotel-reservation-1"
    assert "inspect" in context["allowed_operations"]
    assert "start_scenario" in context["allowed_operations"]


def test_get_unknown_target_returns_404(targets_client):
    response = targets_client.get("/api/v1/targets/non-existent-target")
    assert response.status_code == 404
