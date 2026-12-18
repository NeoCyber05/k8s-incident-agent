from __future__ import annotations

import asyncio

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest
from tests.mongo_seed import seed, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.chat_sessions.api import chat_sessions_router
from k8s_incident_agent.llm.api import chat_model_router, llm_router
from k8s_incident_agent.llm.models import LlmConnectionModel
from k8s_incident_agent.llm.secrets import encrypt_api_key
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.database import get_db_session
from k8s_incident_agent.platform_kernel.errors import DomainError

TOKEN = "model-options-admin"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def api(mongo_session_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    factory = mongo_session_factory

    async def setup():
        async with factory() as session:
            from datetime import datetime, timezone
            from uuid import uuid4
            profile_id = str(uuid4())
            now = datetime.now(timezone.utc)
            await seed(session, LlmConnectionModel(
                id=profile_id, name="Gemini team", provider="gemini", base_url=None,
                model="gemini-2.5-flash", timeout_seconds=30,
                encrypted_api_key=encrypt_api_key("gemini-secret"), api_key_hint="…cret",
                enabled=True, revision=1, created_at=now, updated_at=now,
            ))
            await flush(session)
            return profile_id

    profile_id = asyncio.run(setup())

    async def get_session():
        async with factory() as session:
            yield session

    app = FastAPI()

    @app.exception_handler(DomainError)
    async def domain_error(_request: Request, exc: DomainError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)

    app.include_router(chat_sessions_router)
    app.include_router(chat_model_router)
    app.include_router(llm_router)
    app.dependency_overrides[get_db_session] = get_session
    yield TestClient(app), profile_id
    asyncio.run(engine.dispose())


def test_chat_model_options_are_public_safe_and_exclude_embeddings(api):
    client, _profile_id = api
    response = client.get("/api/v1/chat/model-options")
    assert response.status_code == 200
    body = response.json()
    assert body["items"][0]["provider"] == "gemini"
    assert all(item["kind"] == "chat" for item in body["items"][0]["models"])
    assert "gemini-secret" not in response.text
    assert "api_key_hint" not in response.text
    assert "base_url" not in response.text
    assert body["assistant_default"]["provider"]


def test_model_choice_is_scoped_to_one_session_and_supports_reset(api):
    client, profile_id = api
    created = client.post("/api/v1/chat/sessions", json={
        "scope": {"type": "SYSTEM"},
        "llm_selection": {"connection_id": profile_id, "model": "gemini-2.5-pro"},
    })
    assert created.status_code == 201
    first = created.json()
    assert first["llm_selection"]["model"] == "gemini-2.5-pro"
    assert first["llm_selection_revision"] == 1
    other = client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}).json()

    reset = client.patch(f"/api/v1/chat/sessions/{first['id']}/model", json={
        "selection": None, "expected_revision": 1,
    })
    assert reset.status_code == 200
    assert reset.json()["llm_selection"] is None
    assert reset.json()["llm_selection_revision"] == 2
    untouched = client.get(f"/api/v1/chat/sessions/{other['id']}").json()
    assert untouched["llm_selection"] is None
    assert untouched["llm_selection_revision"] == 0


def test_model_choice_rejects_stale_revision_and_missing_profiles(api):
    client, profile_id = api
    session = client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}).json()
    stale = client.patch(f"/api/v1/chat/sessions/{session['id']}/model", json={
        "selection": {"connection_id": profile_id, "model": None}, "expected_revision": 1,
    })
    missing = client.patch(f"/api/v1/chat/sessions/{session['id']}/model", json={
        "selection": {"connection_id": "f4f794b6-701e-4e91-8e33-92a6022e4f58", "model": None},
        "expected_revision": 0,
    })
    assert stale.status_code == 409
    assert missing.status_code == 404
