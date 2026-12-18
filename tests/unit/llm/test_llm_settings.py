from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import httpx
import pytest

from k8s_incident_agent.llm import api as llm_api
from k8s_incident_agent.llm import runtime, service
from k8s_incident_agent.llm.models import LLM_SETTINGS_ROW_ID
from k8s_incident_agent.llm.runtime import LlmConnection, resolve_llm_for
from k8s_incident_agent.llm.secrets import decrypt_api_key
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import DomainError

TOKEN = "llm-admin-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
GATEWAY = "https://stream-netmind.viettel.vn/aigw/ai/v1"
KEY = "sk-test0123456789abcd"


@pytest.fixture
def db(sync_mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    return sync_mongo_db


@pytest.fixture
def client(db):
    app = FastAPI()

    @app.exception_handler(DomainError)
    async def domain_error(_request: Request, exc: DomainError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)

    app.include_router(llm_api.llm_router)
    # One portal (event loop) for the whole test: the async Mongo client binds to it.
    with TestClient(app) as test_client:
        yield test_client


def _save(client, **overrides):
    body = {"provider": "openai_compatible", "base_url": GATEWAY, "model": "minimax-m3", "api_key": KEY}
    body.update(overrides)
    return client.put("/api/v1/llm/settings", json=body, headers=AUTH)


def _row(db) -> SimpleNamespace:
    document = db.llm_settings.find_one({"_id": LLM_SETTINGS_ROW_ID})
    return SimpleNamespace(**document) if document else None


def test_settings_do_not_require_integrations_admin_token(client):
    assert client.get("/api/v1/llm/settings").status_code == 200


def test_defaults_to_environment_settings(client):
    body = client.get("/api/v1/llm/settings", headers=AUTH).json()
    assert body["source"] == "environment"
    assert body["model"] == settings.LLM_MODEL


def test_save_encrypts_key_and_never_returns_it(client, db):
    response = _save(client)
    assert response.status_code == 200
    body = response.json()
    assert KEY not in response.text
    assert body["source"] == "database"
    assert body["api_key_configured"] is True
    assert body["api_key_hint"] == "sk-…abcd"

    row = _row(db)
    assert KEY not in str(row.encrypted_api_key)
    assert decrypt_api_key(row.encrypted_api_key) == KEY


def test_update_without_key_keeps_saved_key_and_clear_removes_it(client, db):
    _save(client)
    _save(client, model="glm-5-2", api_key=None)
    row = _row(db)
    assert row.model == "glm-5-2"
    assert decrypt_api_key(row.encrypted_api_key) == KEY

    _save(client, api_key=None, clear_api_key=True)
    assert _row(db).encrypted_api_key is None


def test_reset_falls_back_to_environment(client):
    _save(client)
    body = client.delete("/api/v1/llm/settings", headers=AUTH).json()
    assert body["source"] == "environment"


def test_draft_probe_uses_gateway_route_and_saved_key(client, monkeypatch):
    _save(client)
    seen = {}

    async def fake_completion(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="pong"))])

    monkeypatch.setattr(service.litellm, "acompletion", fake_completion)
    draft = {"provider": "openai_compatible", "base_url": GATEWAY, "model": "qwen3-4b"}
    result = client.post("/api/v1/llm/test", json=draft, headers=AUTH).json()

    assert result == {"ok": True, "model": "qwen3-4b", "latency_ms": result["latency_ms"], "reply": "pong", "error": None}
    assert seen["model"] == "openai/qwen3-4b"
    assert seen["base_url"] == GATEWAY
    assert seen["api_key"] == KEY


def test_probe_explains_auth_failure(client, monkeypatch):
    _save(client)

    async def unauthorized(**kwargs):
        raise service.litellm.AuthenticationError("bad key", llm_provider="openai", model="minimax-m3")

    monkeypatch.setattr(service.litellm, "acompletion", unauthorized)
    result = client.post("/api/v1/llm/test", headers=AUTH).json()
    assert result["ok"] is False
    assert result["error"].startswith("401")


def test_rejects_non_http_base_url(client):
    assert _save(client, base_url="file:///etc/passwd").status_code == 422


def test_litellm_model_mapping():
    gateway = LlmConnection("openai_compatible", "minimax-m3", KEY, GATEWAY, 30.0, "database")
    assert gateway.litellm_model == "openai/minimax-m3"
    env = LlmConnection("litellm", "gemini/gemini-2.0-flash", "k", None, 30.0, "environment")
    assert env.litellm_model == "gemini/gemini-2.0-flash"


def test_gemini_model_mapping():
    for model in ("gemini-2.5-flash", "models/gemini-2.5-flash", "gemini/gemini-2.5-flash"):
        connection = LlmConnection("gemini", model, "k", None, 30.0, "database")
        assert connection.litellm_model == "gemini/gemini-2.5-flash"


def test_gemini_save_drops_base_url_and_probe_uses_gemini_route(client, db, monkeypatch):
    response = _save(client, provider="gemini", model="gemini-2.5-flash", api_key="AIza-gemini-key-wxyz")
    assert response.status_code == 200
    assert response.json()["base_url"] is None
    assert _row(db).provider == "gemini"
    seen = {}

    async def fake_completion(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="pong"))])

    monkeypatch.setattr(service.litellm, "acompletion", fake_completion)
    assert client.post("/api/v1/llm/test", headers=AUTH).json()["ok"] is True
    assert (seen["model"], seen["base_url"], seen["api_key"]) == (
        "gemini/gemini-2.5-flash",
        None,
        "AIza-gemini-key-wxyz",
    )


def test_switching_provider_requires_a_new_key(client, db):
    _save(client)
    response = _save(client, provider="gemini", model="gemini-2.5-flash", api_key=None)
    assert response.status_code == 400
    assert _row(db).provider == "openai_compatible"


def test_draft_for_other_provider_does_not_reuse_saved_key(client, monkeypatch):
    _save(client)
    draft = {"provider": "gemini", "model": "gemini-2.5-flash"}
    response = client.post("/api/v1/llm/models", json=draft, headers=AUTH)
    assert response.status_code == 400
    assert "API key" in response.json()["detail"]


def test_lists_gemini_models_with_pagination(client, monkeypatch):
    pages = [
        {
            "models": [
                {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro",
                 "supportedGenerationMethods": ["generateContent", "countTokens"]},
                {"name": "models/text-embedding-004", "displayName": "Text Embedding 004",
                 "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/aqa", "supportedGenerationMethods": ["generateAnswer"]},
            ],
            "nextPageToken": "p2",
        },
        {"models": [{"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash",
                     "supportedGenerationMethods": ["generateContent"]}]},
    ]
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=pages[len(calls) - 1])

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        service.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
    )
    draft = {"provider": "gemini", "model": "gemini-2.5-flash", "api_key": "AIza-key"}
    body = client.post("/api/v1/llm/models", json=draft, headers=AUTH).json()

    assert [item["id"] for item in body["items"]] == ["gemini-2.5-flash", "gemini-2.5-pro", "text-embedding-004"]
    assert body["items"][-1]["kind"] == "embedding"
    assert calls[0].headers["x-goog-api-key"] == "AIza-key"
    assert calls[0].url.host == "generativelanguage.googleapis.com"
    assert calls[1].url.params["pageToken"] == "p2"


def test_gemini_invalid_key_is_explained(client, monkeypatch):
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT"}}))
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **kw: real_client(transport=transport, **kw))
    draft = {"provider": "gemini", "model": "gemini-2.5-flash", "api_key": "bad"}
    response = client.post("/api/v1/llm/models", json=draft, headers=AUTH)
    assert response.status_code == 502
    assert "Gemini" in response.json()["detail"]


def test_resolver_prefers_database_and_survives_db_errors(monkeypatch):
    saved = LlmConnection("openai_compatible", "glm-5-2", KEY, GATEWAY, 45.0, "database")

    async def from_db():
        return saved

    runtime.invalidate_llm_connection_cache()
    monkeypatch.setattr(runtime, "_load_from_database", from_db)
    assert asyncio.run(resolve_llm_for()) == saved
    assert asyncio.run(resolve_llm_for(timeout=5.0)).timeout_seconds == 5.0
    explicit = asyncio.run(resolve_llm_for(model="test/model", api_key="k"))
    assert (explicit.model, explicit.source) == ("test/model", "explicit")

    async def broken():
        raise ConnectionError("db down")

    runtime.invalidate_llm_connection_cache()
    monkeypatch.setattr(runtime, "_load_from_database", broken)
    assert asyncio.run(resolve_llm_for()).source == "environment"
    runtime.invalidate_llm_connection_cache()


def test_chat_provider_follows_saved_connection(monkeypatch):
    from k8s_incident_agent.agent.chat import provider as chat_provider

    saved = LlmConnection("openai_compatible", "minimax-m3", KEY, GATEWAY, 30.0, "database")

    async def resolve(**kwargs):
        return saved

    seen = {}

    async def fake_completion(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="xin chào", tool_calls=None))]
        )

    monkeypatch.setattr(chat_provider, "resolve_llm_for", resolve)
    monkeypatch.setattr(chat_provider.litellm, "acompletion", fake_completion)
    decision = asyncio.run(chat_provider.LiteLlmChatProvider().decide([{"role": "user", "content": "hi"}], []))
    assert decision.message == "xin chào"
    assert (seen["model"], seen["base_url"], seen["api_key"]) == ("openai/minimax-m3", GATEWAY, KEY)
