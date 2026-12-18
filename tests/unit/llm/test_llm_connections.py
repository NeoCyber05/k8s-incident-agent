from __future__ import annotations


from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest
import httpx

from k8s_incident_agent.llm.api import llm_router
from k8s_incident_agent.llm.secrets import decrypt_api_key
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import DomainError

TOKEN = "llm-connections-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def db(sync_mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    return sync_mongo_db


@pytest.fixture
def client(db):
    app = FastAPI()

    @app.exception_handler(DomainError)
    async def handle_domain_error(_request: Request, exc: DomainError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)

    app.include_router(llm_router)
    # One portal (event loop) for the whole test: the async Mongo client binds to it.
    with TestClient(app) as test_client:
        yield test_client


def _create(client, provider: str, model: str, api_key: str, **extra):
    body = {"name": f"{provider} profile", "provider": provider, "model": model,
            "timeout_seconds": 30, "api_key": api_key}
    if provider == "openai_compatible":
        body["base_url"] = "https://gateway.example/v1"
    body.update(extra)
    return client.post("/api/v1/llm/connections", json=body)


def test_profiles_keep_distinct_keys_and_never_return_secrets(client, db):
    gateway = _create(client, "openai_compatible", "gateway-chat", "gateway-secret")
    gemini = _create(client, "gemini", "gemini-2.5-flash", "gemini-secret")

    assert gateway.status_code == gemini.status_code == 201
    assert gateway.json()["id"] != gemini.json()["id"]
    listed = client.get("/api/v1/llm/connections", headers=AUTH)
    assert listed.status_code == 200
    assert "gateway-secret" not in listed.text and "gemini-secret" not in listed.text

    keys = {row["provider"]: decrypt_api_key(row["encrypted_api_key"]) for row in db.llm_connections.find({})}
    assert keys == {"openai_compatible": "gateway-secret", "gemini": "gemini-secret"}


def test_openrouter_profile_persists_and_can_bind_every_consumer(client, db):
    created = _create(client, "openrouter", "openai/gpt-4o-mini", "router-test-key")
    assert created.status_code == 201
    profile = created.json()
    assert profile["provider"] == "openrouter"
    assert profile["base_url"] == "https://openrouter.ai/api/v1"
    assert "router-test-key" not in created.text
    stored = db.llm_connections.find_one({"_id": profile["id"]})
    assert decrypt_api_key(stored["encrypted_api_key"]) == "router-test-key"

    bindings = client.get("/api/v1/llm/bindings").json()["items"]
    for purpose in ("assistant", "rca", "agent"):
        revision = next(item["revision"] for item in bindings if item["purpose"] == purpose)
        response = client.put(f"/api/v1/llm/bindings/{purpose}", json={
            "expected_revision": revision,
            "selection": {"connection_id": profile["id"], "model": "google/gemini-2.5-flash"},
        })
        assert response.status_code == 200
        assert response.json()["provider"] == "openrouter"
        assert response.json()["effective_model"] == "google/gemini-2.5-flash"

    usage = client.get("/api/v1/llm/usage")
    assert usage.status_code == 200
    configured = [consumer["configured"] for consumer in usage.json()["consumers"] if consumer["configured"]]
    assert any(snapshot["provider"] == "openrouter" for snapshot in configured)
    assert "router-test-key" not in usage.text
    updated = client.patch(f"/api/v1/llm/connections/{profile['id']}", json={
        "expected_revision": profile["revision"], "base_url": None,
    })
    assert updated.status_code == 200
    assert updated.json()["base_url"] == "https://openrouter.ai/api/v1"


def test_openrouter_can_discover_models_before_choosing_one(client, monkeypatch):
    async_client = httpx.AsyncClient

    def handler(request):
        assert str(request.url) == "https://openrouter.ai/api/v1/models"
        return httpx.Response(200, json={"data": [
            {"id": "openai/gpt-4o-mini", "name": "OpenAI: GPT-4o mini", "architecture": {"output_modalities": ["text"]}},
        ]})

    monkeypatch.setattr("k8s_incident_agent.llm.service.httpx.AsyncClient", lambda **kwargs: async_client(
        **kwargs, transport=httpx.MockTransport(handler)))
    response = client.post("/api/v1/llm/connections/models-draft", json={"draft": {
        "provider": "openrouter", "model": "", "api_key": "router-test-key",
    }})
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == "openai/gpt-4o-mini"
    probe = client.post("/api/v1/llm/connections/test-draft", json={"draft": {
        "provider": "openrouter", "model": "", "api_key": "router-test-key",
    }})
    assert probe.status_code == 422


def test_profile_update_preserves_key_and_checks_revision(client):
    created = _create(client, "gemini", "gemini-2.5-flash", "gemini-secret").json()
    updated = client.patch(
        f"/api/v1/llm/connections/{created['id']}",
        headers=AUTH,
        json={"expected_revision": 1, "model": "gemini-2.5-pro"},
    )
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert updated.json()["api_key_configured"] is True
    stale = client.patch(
        f"/api/v1/llm/connections/{created['id']}", headers=AUTH,
        json={"expected_revision": 1, "name": "old tab"},
    )
    assert stale.status_code == 409


def test_binding_change_is_revisioned_and_prevents_disabling_in_use_profile(client):
    created = _create(client, "gemini", "gemini-2.5-flash", "gemini-secret").json()
    initial = client.get("/api/v1/llm/bindings", headers=AUTH)
    assert initial.status_code == 200
    assert len(initial.json()["items"]) == 4

    saved = client.put("/api/v1/llm/bindings/assistant", headers=AUTH, json={
        "expected_revision": 0,
        "selection": {"connection_id": created["id"], "model": None},
    })
    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    assert saved.json()["connection_name"] == created["name"]
    stale = client.put("/api/v1/llm/bindings/assistant", headers=AUTH, json={
        "expected_revision": 0, "selection": None,
    })
    assert stale.status_code == 409
    disabled = client.patch(f"/api/v1/llm/connections/{created['id']}", headers=AUTH, json={
        "expected_revision": 1, "enabled": False,
    })
    assert disabled.status_code == 409


def test_provider_management_works_without_integrations_admin_token(client):
    created = _create(client, "openai_compatible", "model", "secret")
    assert created.status_code == 201
    profile = created.json()
    listed = client.get("/api/v1/llm/connections")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["id"] == profile["id"]
    assert "secret" not in listed.text
    updated = client.patch(f"/api/v1/llm/connections/{profile['id']}", json={
        "expected_revision": profile["revision"], "model": "new-model",
    })
    assert updated.status_code == 200
    assert updated.json()["model"] == "new-model"
    bindings = client.get("/api/v1/llm/bindings")
    assert bindings.status_code == 200
    assistant = next(item for item in bindings.json()["items"] if item["purpose"] == "assistant")
    saved = client.put("/api/v1/llm/bindings/assistant", json={
        "expected_revision": assistant["revision"],
        "selection": {"connection_id": profile["id"], "model": "new-model"},
    })
    assert saved.status_code == 200
    assert saved.json()["effective_model"] == "new-model"
    assert client.get("/api/v1/llm/usage").status_code == 200
