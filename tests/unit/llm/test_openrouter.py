from datetime import datetime, timezone
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from k8s_incident_agent.llm.connections import LlmConnectionCreate
from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot
from k8s_incident_agent.llm.runtime import LlmConnection
from k8s_incident_agent.llm.service import list_remote_models, probe_connection

BASE_URL = "https://openrouter.ai/api/v1"


def connection(model="google/gemini-2.5-flash", base_url=None):
    return LlmConnection(provider="openrouter", model=model, api_key="test-key",
                         base_url=base_url, timeout_seconds=30, source="explicit")


def test_openrouter_profile_defaults_endpoint_and_keeps_model_slug():
    profile = LlmConnectionCreate(name="OpenRouter", provider="openrouter",
                                  model="google/gemini-2.5-flash", api_key="test-key")
    assert profile.base_url == BASE_URL
    assert profile.model == "google/gemini-2.5-flash"


@pytest.mark.parametrize("model", ["google/gemini-2.5-flash", "openai/gpt-4o-mini", "openrouter/auto", "openrouter/free"])
def test_openrouter_runtime_routes_full_vendor_slug(model):
    import litellm

    kwargs = connection(model).completion_kwargs()
    assert kwargs["model"] == f"openrouter/{model}"
    assert kwargs["base_url"] == BASE_URL
    api_model, provider, _, _ = litellm.get_llm_provider(
        model=kwargs["model"], api_base=kwargs["base_url"], api_key="test-key")
    assert api_model == model and provider == "openrouter"


def test_openrouter_execution_snapshot_retains_provider_identity():
    snapshot = LlmExecutionSnapshot(purpose="assistant", connection_name="Router",
                                   provider="openrouter", requested_model="openai/gpt-4o-mini",
                                   selection_source="purpose", resolved_at=datetime.now(timezone.utc))
    assert snapshot.model_dump()["provider"] == "openrouter"


async def test_openrouter_discovery_uses_catalog_names_and_excludes_non_text_models(monkeypatch):
    async_client = httpx.AsyncClient

    def handler(request):
        assert str(request.url) == f"{BASE_URL}/models"
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(200, json={"data": [
            {"id": "google/gemini-2.5-flash", "name": "Google: Gemini 2.5 Flash", "architecture": {"output_modalities": ["text"]}},
            {"id": "openai/gpt-4o-mini", "name": "OpenAI: GPT-4o mini", "architecture": {"output_modalities": ["text"]}},
            {"id": "vendor/image", "architecture": {"output_modalities": ["image"]}},
            {"id": "vendor/embedding", "architecture": {"output_modalities": ["embeddings"]}},
        ]})

    monkeypatch.setattr("k8s_incident_agent.llm.service.httpx.AsyncClient", lambda **kwargs: async_client(
        **kwargs, transport=httpx.MockTransport(handler)))
    models = await list_remote_models(connection())
    assert [(m.id, m.name, m.vendor) for m in models] == [
        ("google/gemini-2.5-flash", "Google: Gemini 2.5 Flash", "google"),
        ("openai/gpt-4o-mini", "OpenAI: GPT-4o mini", "openai"),
    ]


async def test_openrouter_probe_sends_to_router_and_retains_requested_model(monkeypatch):
    async def complete(**kwargs):
        assert kwargs["model"] == "openrouter/openai/gpt-4o-mini"
        assert kwargs["base_url"] == BASE_URL
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="pong"))])

    monkeypatch.setattr("k8s_incident_agent.llm.service.litellm.acompletion", complete)
    result = await probe_connection(connection("openai/gpt-4o-mini"))
    assert result.ok and result.reply == "pong" and result.model == "openai/gpt-4o-mini"


async def test_mongo_schema_reconciles_existing_provider_validator(mongo_db, monkeypatch):
    from pymongo.errors import WriteError
    from k8s_incident_agent.llm.connections import LlmConnectionsService
    from k8s_incident_agent.llm.schema import collection_specs
    from k8s_incident_agent.platform_kernel.config import settings
    from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema

    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    spec = next(item for item in collection_specs() if item.name == "llm_connections")
    legacy_validator = deepcopy(spec.validator)
    legacy_validator["$jsonSchema"]["properties"]["provider"]["enum"] = ["openai_compatible", "gemini", "litellm"]
    await ensure_schema(mongo_db, (replace(spec, validator=legacy_validator),))
    service = LlmConnectionsService(mongo_db)
    body = LlmConnectionCreate(name="Router", provider="openrouter", model="openai/gpt-4o-mini", api_key="test-key")
    with pytest.raises(WriteError):
        await service.create(body)
    await ensure_schema(mongo_db, (spec,))
    saved = await service.create(body)
    assert saved.provider == "openrouter"
    assert (await mongo_db.llm_connections.find_one({"_id": saved.id}))["model"] == "openai/gpt-4o-mini"
