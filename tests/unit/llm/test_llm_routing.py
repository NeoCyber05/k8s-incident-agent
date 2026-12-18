from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from tests.mongo_seed import seed, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.llm.contracts import LlmSelection
from k8s_incident_agent.llm.models import LlmBindingModel, LlmConnectionModel, LlmSettingsModel
from k8s_incident_agent.llm.routing import resolve_llm_for_purpose
from k8s_incident_agent.llm.runtime import environment_connection
from k8s_incident_agent.llm.secrets import encrypt_api_key
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import DomainError


@pytest.fixture
def routing_db(mongo_session_factory, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    factory = mongo_session_factory

    async def setup():
        async with factory() as session:
            now = datetime.now(timezone.utc)
            gateway_id, gemini_id = str(uuid4()), str(uuid4())
            await seed(session, [
                LlmConnectionModel(id=gateway_id, name="Gateway", provider="openai_compatible",
                    base_url="https://gateway.example/v1", model="gateway-default", timeout_seconds=30,
                    encrypted_api_key=encrypt_api_key("gateway-secret"), api_key_hint="…cret", enabled=True,
                    revision=2, created_at=now, updated_at=now),
                LlmConnectionModel(id=gemini_id, name="Gemini", provider="gemini", base_url=None,
                    model="gemini-default", timeout_seconds=40, encrypted_api_key=encrypt_api_key("gemini-secret"),
                    api_key_hint="…cret", enabled=True, revision=3, created_at=now, updated_at=now),
                LlmBindingModel(purpose="default", connection_id=gateway_id, model=None, revision=4, updated_at=now),
                LlmBindingModel(purpose="assistant", connection_id=None, model=None, revision=1, updated_at=now),
                LlmBindingModel(purpose="rca", connection_id=gemini_id, model="gemini-rca", revision=5, updated_at=now),
                LlmBindingModel(purpose="agent", connection_id=None, model=None, revision=0, updated_at=now),
            ])
            await flush(session)
        return gateway_id, gemini_id

    ids = asyncio.run(setup())
    yield factory, ids
    asyncio.run(engine.dispose())


def test_purpose_resolution_inherits_default_but_keeps_rca_binding(routing_db):
    factory, (gateway_id, _gemini_id) = routing_db

    async def resolve():
        async with factory() as session:
            assistant = await resolve_llm_for_purpose("assistant", db=session)
            rca = await resolve_llm_for_purpose("rca", db=session)
            assert assistant.snapshot.selection_source == "default"
            assert assistant.connection.model == "gateway-default"
            assert assistant.connection.api_key == "gateway-secret"
            assert rca.snapshot.selection_source == "purpose"
            assert rca.connection.model == "gemini-rca"
            assert rca.connection.api_key == "gemini-secret"
            assert assistant.snapshot.connection_id == gateway_id
            assert rca.snapshot.provider == "gemini"

    asyncio.run(resolve())


def test_session_override_is_only_applied_to_assistant(routing_db):
    factory, (_gateway_id, gemini_id) = routing_db

    async def resolve():
        selection = LlmSelection(connection_id=gemini_id, model="gemini-session")
        async with factory() as session:
            assistant = await resolve_llm_for_purpose(
                "assistant", session_selection=selection, session_revision=2, db=session
            )
            assert assistant.snapshot.selection_source == "session"
            assert assistant.snapshot.session_revision == 2
            assert assistant.connection.model == "gemini-session"
            rca = await resolve_llm_for_purpose("rca", session_selection=selection, db=session)
            assert rca.connection.model == "gemini-rca"

    asyncio.run(resolve())


def test_unconfigured_routing_uses_environment_and_disabled_selection_errors(routing_db):
    factory, (gateway_id, _gemini_id) = routing_db

    async def resolve():
        async with factory() as session:
            env_model = environment_connection().model
            await session.execute(__import__("sqlalchemy").delete(LlmBindingModel))
            await session.execute(__import__("sqlalchemy").delete(LlmConnectionModel))
            await flush(session)
            assert (await resolve_llm_for_purpose("assistant", db=session)).connection.model == env_model

            disabled_id = str(uuid4())
            now = datetime.now(timezone.utc)
            await seed(session, LlmConnectionModel(id=disabled_id, name="Off", provider="gemini", base_url=None,
                model="gemini-off", timeout_seconds=30, encrypted_api_key=encrypt_api_key("k"),
                api_key_hint="…", enabled=False, revision=1, created_at=now, updated_at=now))
            await flush(session)
            with pytest.raises(DomainError) as error:
                await resolve_llm_for_purpose("assistant", session_selection={"connection_id": disabled_id}, db=session)
            assert error.value.status_code == 409

    asyncio.run(resolve())


def test_rca_litellm_provider_stays_pinned_and_records_response_model(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot, ResolvedLlm
    from k8s_incident_agent.rca import providers as rca_providers
    from k8s_incident_agent.llm.runtime import LlmConnection

    now = datetime.now(timezone.utc)
    connection = LlmConnection("openai_compatible", "gateway-alias", "private-key",
                               "https://gateway.example/v1", 60, "database")
    snapshot = LlmExecutionSnapshot(
        purpose="rca", connection_id=str(uuid4()), connection_name="Gateway", provider="openai_compatible",
        requested_model="gateway-alias", selection_source="purpose", connection_revision=2,
        binding_revision=3, resolved_at=now,
    )
    provider = rca_providers.LiteLlmProvider(resolved=ResolvedLlm(connection, snapshot))
    resolver = AsyncMock(side_effect=AssertionError("must use pinned provider"))
    monkeypatch.setattr(rca_providers, "resolve_llm_for", resolver)
    seen = {}

    async def completion(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(model="upstream-real-model", usage=None)

    monkeypatch.setattr(rca_providers.litellm, "acompletion", completion)

    async def call():
        await provider._completion(messages=[])

    asyncio.run(call())
    assert seen["model"] == "openai/gateway-alias"
    assert seen["api_key"] == "private-key"
    assert provider.execution_snapshot.invocation_status == "responded"
    assert provider.execution_snapshot.response_models == ["upstream-real-model"]
    resolver.assert_not_awaited()
