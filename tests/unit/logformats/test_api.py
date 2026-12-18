from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest

from k8s_incident_agent import mongo_collections
from k8s_incident_agent.platform_kernel.errors import AuthenticationError
from k8s_incident_agent.logformats import api as log_api
from k8s_incident_agent.logformats import registry as registry_module
from k8s_incident_agent.logformats.infer_llm import LlmInferenceError
from k8s_incident_agent.logformats.preview import shutdown_preview_pool
from k8s_incident_agent.logformats.registry import RegistryHolder
from k8s_incident_agent.logformats.safety import RateLimiter
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import create_client, get_mongo_database
from tests.conftest import DEFAULT_TEST_URI

TOKEN = "log-formats-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASE = "/api/v1/log-formats"
NGINX = '192.168.1.1 - - [11/Oct/2026:10:00:01 +0700] "GET /login?password=abc HTTP/1.1" 503 512 "-" "curl/8.0"'
SPRING = (
    "2026-10-11 10:00:01.123 ERROR 1 --- [main] Pay : failed\n"
    "\tat com.example.Pay.run(Pay.java:42)\n"
    "2026-10-11 10:00:02.000  INFO 1 --- [main] Pay : ok"
)


@pytest.fixture(autouse=True, scope="module")
def _pool():
    yield
    shutdown_preview_pool()


@pytest.fixture
def client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(registry_module, "_holder", RegistryHolder())
    monkeypatch.setattr(log_api, "_sample_limiter", RateLimiter(per_minute=1000))
    monkeypatch.setattr(log_api, "_llm_limiter", RateLimiter(per_minute=1000))
    holder: dict[str, Any] = {}

    def database():
        if "client" not in holder:
            holder["client"] = create_client(os.getenv("MONGODB_TEST_URI", DEFAULT_TEST_URI))
        return holder["client"][mongo_db.name]

    app = FastAPI()

    @app.exception_handler(AuthenticationError)
    async def unauthorized(_request, exc: AuthenticationError):
        # create_app registers the same mapping inside its factory.
        return JSONResponse(status_code=401, content={"detail": exc.message})

    app.include_router(log_api.log_formats_router)
    app.dependency_overrides[get_mongo_database] = database
    app.dependency_overrides[log_api.get_known_services] = lambda: ["payment-service", "sample-service"]
    with TestClient(app) as http:
        try:
            http.portal.call(mongo_collections.bootstrap, database())
            yield http
        finally:
            http.portal.call(holder["client"].close)


def detect(client, text):
    response = client.post(f"{BASE}/detect", json={"sample_text": text}, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def save_body(client, log_type="spring_app", services=("payment-service",)):
    detected = detect(client, SPRING)
    best = detected["candidates"][0]
    draft = {
        "log_type": log_type,
        "parser": best["parser"],
        "parser_expression": best["parser_expression"],
        "field_mapping": best["field_mapping"],
        "severity_mapping": best["severity_mapping"],
        "multiline": detected["multiline"],
    }
    return {"draft": draft, "services": list(services), "sample_records": detected["records"],
            "source": {"detector_id": best["detector_id"], "llm_assisted": False}}


def test_requires_admin_token(client):
    assert client.get(BASE).status_code == 401


def test_detect_redacts_and_ranks(client):
    body = detect(client, NGINX)
    assert body["candidates"][0]["detector_id"] == "http_combined"
    assert "abc" not in body["records"][0]
    assert body["multiline"] is None and body["suggest_llm"] is False


def test_detect_merges_multiline(client):
    body = detect(client, SPRING)
    assert len(body["records"]) == 2
    assert body["multiline"]["first_line_pattern"].startswith("^")
    assert body["candidates"][0]["detector_id"] == "timestamp_level_message"


def test_detect_rejects_oversized_sample_by_bytes(client):
    response = client.post(f"{BASE}/detect", json={"sample_text": "é" * 40000}, headers=AUTH)
    assert response.status_code == 413


def test_preview_and_unsafe_expression(client):
    body = save_body(client)
    response = client.post(f"{BASE}/preview", json={"draft": body["draft"], "records": body["sample_records"]}, headers=AUTH)
    assert response.status_code == 200 and response.json()["match_ratio"] == 1.0
    bad = {**body["draft"], "parser_expression": r"^(?P<timestamp>(a+)+) (?P<level>x) (?P<message>.*)$"}
    response = client.post(f"{BASE}/preview", json={"draft": bad, "records": body["sample_records"]}, headers=AUTH)
    assert response.status_code == 422 and "nested" in response.json()["detail"]


def test_create_list_and_live_registry(client):
    response = client.post(BASE, json=save_body(client), headers=AUTH)
    assert response.status_code == 201, response.text
    assert response.json()["revision"] == 1
    items = {item["log_type"]: item for item in client.get(BASE, headers=AUTH).json()["items"]}
    assert items["application_json"]["builtin"] is True
    assert items["spring_app"]["builtin"] is False and items["spring_app"]["services"] == ["payment-service"]
    live = registry_module.live_log_profiles()
    assert live.default_for_service("payment-service") == "spring_app"


def test_create_conflicts_and_validation(client):
    assert client.post(BASE, json=save_body(client, log_type="application_json"), headers=AUTH).status_code == 409
    assert client.post(BASE, json=save_body(client, services=["ghost"]), headers=AUTH).status_code == 422
    assert client.post(BASE, json=save_body(client), headers=AUTH).status_code == 201
    assert client.post(BASE, json=save_body(client, log_type="other_app"), headers=AUTH).status_code == 409


def test_update_with_revision(client):
    client.post(BASE, json=save_body(client), headers=AUTH)
    body = save_body(client, services=())
    stale = client.put(f"{BASE}/spring_app", json={**body, "expected_revision": 9}, headers=AUTH)
    assert stale.status_code == 409
    fresh = client.put(f"{BASE}/spring_app", json={**body, "expected_revision": 1}, headers=AUTH)
    assert fresh.status_code == 200 and fresh.json()["revision"] == 2 and fresh.json()["services"] == []
    mismatch = client.put(f"{BASE}/other", json={**body, "expected_revision": 2}, headers=AUTH)
    assert mismatch.status_code == 422


def test_delete_requires_force_when_bound(client):
    client.post(BASE, json=save_body(client), headers=AUTH)
    assert client.delete(f"{BASE}/spring_app", headers=AUTH).status_code == 409
    assert client.delete(f"{BASE}/spring_app", params={"force": "true"}, headers=AUTH).status_code == 204
    assert client.get(f"{BASE}/spring_app", headers=AUTH).status_code == 404
    assert client.delete(f"{BASE}/application_json", headers=AUTH).status_code == 409


def test_detail_and_snippets(client):
    client.post(BASE, json=save_body(client), headers=AUTH)
    detail = client.get(f"{BASE}/spring_app", headers=AUTH).json()
    assert len(detail["sample_records"]) == 2
    builtin = client.get(f"{BASE}/application_json", headers=AUTH).json()
    assert builtin["builtin"] is True
    response = client.get(f"{BASE}/spring_app/snippets", params={"service": "payment-service", "environment": "prod"}, headers=AUTH)
    assert response.status_code == 200
    assert 'log_type = "spring_app",' in response.json()["targets"]["alloy"]


def test_services_endpoint(client):
    assert client.get(f"{BASE}/services", headers=AUTH).json() == {"items": ["payment-service", "sample-service"]}


def test_rate_limit_returns_retry_after(client, monkeypatch):
    monkeypatch.setattr(log_api, "_sample_limiter", RateLimiter(per_minute=1))
    detect(client, NGINX)
    response = client.post(f"{BASE}/detect", json={"sample_text": NGINX}, headers=AUTH)
    assert response.status_code == 429 and int(response.headers["Retry-After"]) >= 1


def test_llm_provider_failure_is_503(client, monkeypatch):
    async def failing(_records):
        raise LlmInferenceError("LLM provider failed: RuntimeError")

    monkeypatch.setattr(log_api, "infer_with_llm", failing)
    response = client.post(f"{BASE}/infer-llm", json={"records": [NGINX]}, headers=AUTH)
    assert response.status_code == 503
