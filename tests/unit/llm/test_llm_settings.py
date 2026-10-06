from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.llm import api as llm_api
from aiops_its.llm import runtime, service
from aiops_its.llm.models import LLM_SETTINGS_ROW_ID, LlmSettingsModel
from aiops_its.llm.runtime import LlmConnection, resolve_llm_for
from aiops_its.llm.secrets import decrypt_api_key
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base, get_db_session
from aiops_its.platform_kernel.errors import DomainError

TOKEN = "llm-admin-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
GATEWAY = "https://stream-netmind.viettel.vn/aigw/ai/v1"
KEY = "sk-test0123456789abcd"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'llm.db'}")

    async def create() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(create())
    yield async_sessionmaker(engine, expire_on_commit=False)
    asyncio.run(engine.dispose())


@pytest.fixture
def client(db):
    async def session():
        async with db() as s:
            yield s

    app = FastAPI()

    @app.exception_handler(DomainError)
    async def domain_error(_request: Request, exc: DomainError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)

    app.include_router(llm_api.llm_router)
    app.dependency_overrides[get_db_session] = session
    return TestClient(app)


def _save(client, **overrides):
    body = {"provider": "openai_compatible", "base_url": GATEWAY, "model": "minimax-m3", "api_key": KEY}
    body.update(overrides)
    return client.put("/api/v1/llm/settings", json=body, headers=AUTH)


def _row(db) -> LlmSettingsModel:
    async def load():
        async with db() as s:
            return await s.get(LlmSettingsModel, LLM_SETTINGS_ROW_ID)

    return asyncio.run(load())


def test_requires_admin_token(client):
    assert client.get("/api/v1/llm/settings").status_code == 401
    assert client.get("/api/v1/llm/settings", headers={"Authorization": "Bearer nope"}).status_code == 401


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
    from aiops_its.agent.chat import provider as chat_provider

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
