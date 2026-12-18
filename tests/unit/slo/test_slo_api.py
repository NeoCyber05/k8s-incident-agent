from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from k8s_incident_agent.lab.application_catalog import ApplicationCatalog, load_configured_application_catalog
from k8s_incident_agent.slo.api import slo_router
from k8s_incident_agent.telemetry.prometheus import PrometheusQueryError


class Healthy:
    async def query(self, expression: str):
        return [{"metric": {}, "value": [0, "1" if "<= bool" in expression else "0"]}]

    async def query_range(self, expression: str, start: float, end: float, step: str = "15s"):
        return []


def _client(factory: object, catalog=None) -> TestClient:
    app = FastAPI()
    app.include_router(slo_router)
    app.state.application_catalog = catalog or load_configured_application_catalog()
    app.state.slo_client_factory = factory
    return TestClient(app)


class HealthyFactory:
    def client(self, source_id: str) -> Healthy:
        return Healthy()


def test_overview_lists_enabled_applications_with_states() -> None:
    response = _client(HealthyFactory()).get("/api/v1/slo")
    assert response.status_code == 200
    body = response.json()
    assert {item["application_id"] for item in body["items"]} == {"hotel-reservation", "social-network"}
    assert all(item["state"] == "met" for item in body["items"])
    assert {item["service_name"] for item in body["items"]} == {"frontend", "nginx-thrift"}
    assert body["evaluated_at"].endswith("Z")


def test_unknown_telemetry_source_is_reported_not_raised() -> None:
    class Broken:
        def client(self, source_id: str):
            raise KeyError(source_id)
    response = _client(Broken()).get("/api/v1/slo")
    assert response.status_code == 200
    assert all(item["state"] == "no_data" and "telemetry" in item["reason"] for item in response.json()["items"])


def test_factory_failure_is_no_data_without_exposing_secrets() -> None:
    class Broken:
        def client(self, source_id: str):
            raise RuntimeError("http://name:password@provider")
    response = _client(Broken()).get("/api/v1/slo")
    assert response.status_code == 200
    assert all(item["state"] == "no_data" and item["objectives"] == [] for item in response.json()["items"])
    assert "password" not in response.text


def test_query_failure_does_not_hide_the_other_application() -> None:
    class Failing(Healthy):
        async def query(self, expression: str):
            raise PrometheusQueryError("http://name:password@provider")
    class Factory:
        def __init__(self):
            self.calls = 0
        def client(self, source_id: str):
            self.calls += 1
            return Failing() if self.calls == 1 else Healthy()
    response = _client(Factory()).get("/api/v1/slo")
    assert response.status_code == 200
    assert [item["state"] for item in response.json()["items"]] == ["no_data", "met"]
    assert "password" not in response.text


def test_unexpected_query_provider_failure_is_sanitized() -> None:
    class Failing(Healthy):
        async def query(self, expression: str):
            raise RuntimeError("private-provider-token")
    class Factory:
        def client(self, source_id: str):
            return Failing()
    response = _client(Factory()).get("/api/v1/slo")
    assert response.status_code == 200
    assert all(item["state"] == "no_data" for item in response.json()["items"])
    assert "private-provider-token" not in response.text


def test_disabled_applications_are_filtered() -> None:
    catalog = load_configured_application_catalog()
    applications = tuple(a.model_copy(update={"enabled": a.application_id == "hotel-reservation"}) for a in catalog.list_applications())
    filtered = ApplicationCatalog(applications, catalog.telemetry_sources)
    response = _client(HealthyFactory(), filtered).get("/api/v1/slo")
    assert [item["application_id"] for item in response.json()["items"]] == ["hotel-reservation"]


def test_route_declares_the_slo_overview_response_schema() -> None:
    client = _client(HealthyFactory())
    operation = client.get("/openapi.json").json()["paths"]["/api/v1/slo"]["get"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/SloOverview")
