"""Provider routes for choosing LLM models/endpoints and storing API keys.

Provider management follows the workspace API access model without a separate
Integrations admin token. Keys are write-only; responses only carry short hints
such as ``sk-…a1b2``.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.llm.bindings import LlmBindingResponse, LlmBindingUpdate, LlmBindingsService
from k8s_incident_agent.llm.connections import (
    LlmConnectionCreate,
    LlmConnectionResponse,
    LlmConnectionUpdate,
    LlmConnectionsService,
    LlmDraftRequest,
    LlmModelDiscoveryRequest,
)
from k8s_incident_agent.llm.contracts import LlmBindingPurpose, LlmExecutionSnapshot
from k8s_incident_agent.llm.documents import llm_connection_from_document
from k8s_incident_agent.llm.models import LlmConnectionModel
from k8s_incident_agent.llm.routing import resolve_llm_for_purpose
from k8s_incident_agent.llm.service import (
    GATEWAY_MODELS,
    GEMINI_MODELS,
    LlmModelInfo,
    LlmSettingsResponse,
    LlmSettingsService,
    LlmSettingsUpdate,
    LlmTestResult,
    list_remote_models,
    probe_connection,
)
from k8s_incident_agent.llm.usage import LlmUsageService
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database


async def get_db(request: Request) -> AsyncDatabase:
    if get_mongo_database in request.app.dependency_overrides:
        override = request.app.dependency_overrides[get_mongo_database]
        result = override()
        if hasattr(result, "__await__"):
            return await result
        return result
    if getattr(request.app.state, "mongo_db", None) is not None:
        return request.app.state.mongo_db
    return get_mongo_database()


llm_router = APIRouter(
    prefix="/api/v1/llm",
    tags=["llm"],
)
chat_model_router = APIRouter(prefix="/api/v1/chat", tags=["chat-models"])


class LlmProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str | None = Field(default=None, min_length=1, max_length=256)
    expected_revision: int = Field(ge=1)


class ChatModelOption(BaseModel):
    connection_id: str
    name: str
    provider: str
    default_model: str
    models: list[LlmModelInfo]
    models_source: str
    models_updated_at: str | None = None


class ChatModelOptions(BaseModel):
    items: list[ChatModelOption]
    assistant_default: LlmExecutionSnapshot | None


@chat_model_router.get("/model-options", response_model=ChatModelOptions)
async def get_chat_model_options(db: AsyncDatabase = Depends(get_db)) -> ChatModelOptions:
    cursor = db["llm_connections"].find({"enabled": True}).sort("name", 1)
    rows = [llm_connection_from_document(doc) async for doc in cursor]
    options = []
    for r in rows:
        catalog = r.get("model_catalog") if r.get("model_catalog") and r.get("model_catalog", {}).get("connection_revision") == r.get("revision") else None
        if catalog:
            models = [LlmModelInfo.model_validate(item) for item in catalog.get("items", [])]
            source = "remote"
            updated_at = catalog.get("fetched_at")
        else:
            defaults = GEMINI_MODELS if r.get("provider") == "gemini" else GATEWAY_MODELS if r.get("provider") == "openai_compatible" else []
            models = [LlmModelInfo(**item) for item in defaults]
            source = "catalog"
            updated_at = None
        display_name = r.get("name", "")
        if "cấu hình cũ" in display_name.lower() or "cau hinh cu" in display_name.lower():
            display_name = "Custom Gateway" if r.get("provider") == "openai_compatible" else "Gemini" if r.get("provider") == "gemini" else "AI Gateway"
        options.append(ChatModelOption(
            connection_id=r.get("id", ""), name=display_name, provider=r.get("provider", ""),
            default_model=r.get("model", ""), models=[item for item in models if item.kind == "chat"],
            models_source=source, models_updated_at=updated_at,
        ))
    resolved = await resolve_llm_for_purpose("assistant", db=db)
    snapshot = resolved.snapshot
    if snapshot and ("cấu hình cũ" in snapshot.connection_name.lower() or "cau hinh cu" in snapshot.connection_name.lower()):
        snapshot = snapshot.model_copy(update={
            "connection_name": "Custom Gateway" if snapshot.provider == "openai_compatible" else "Gemini" if snapshot.provider == "gemini" else "AI Gateway"
        })
    return ChatModelOptions(items=options, assistant_default=snapshot)


@llm_router.get("/connections")
async def list_connections(db: AsyncDatabase = Depends(get_db)) -> dict:
    items = await LlmConnectionsService(db).list()
    return {"items": items}


@llm_router.post("/connections", status_code=status.HTTP_201_CREATED, response_model=LlmConnectionResponse)
async def create_connection(
    body: LlmConnectionCreate, db: AsyncDatabase = Depends(get_db)
) -> LlmConnectionResponse:
    return await LlmConnectionsService(db).create(body)


@llm_router.patch("/connections/{connection_id}", response_model=LlmConnectionResponse)
async def update_connection(
    connection_id: str, body: LlmConnectionUpdate, db: AsyncDatabase = Depends(get_db)
) -> LlmConnectionResponse:
    return await LlmConnectionsService(db).update(connection_id, body)


@llm_router.post("/connections/test-draft", response_model=LlmTestResult)
async def test_connection_draft(
    body: LlmDraftRequest, db: AsyncDatabase = Depends(get_db)
) -> LlmTestResult:
    connection = await LlmConnectionsService(db).draft_connection(body)
    return await probe_connection(connection)


@llm_router.post("/connections/models-draft")
async def list_connection_draft_models(
    body: LlmModelDiscoveryRequest, db: AsyncDatabase = Depends(get_db)
) -> dict:
    connection = await LlmConnectionsService(db).draft_connection(body)
    items = await list_remote_models(connection)
    return {"items": items, "total": len(items)}


@llm_router.post("/connections/{connection_id}/models")
async def refresh_connection_models(
    connection_id: str, db: AsyncDatabase = Depends(get_db)
) -> dict:
    items = await LlmConnectionsService(db).models(connection_id)
    return {"items": items, "total": len(items)}


@llm_router.post("/connections/{connection_id}/test", response_model=LlmTestResult)
async def test_saved_connection(
    connection_id: str, body: LlmProbeRequest, db: AsyncDatabase = Depends(get_db)
) -> LlmTestResult:
    return await LlmConnectionsService(db).probe(connection_id, body.model, body.expected_revision)


@llm_router.get("/bindings")
async def list_bindings(db: AsyncDatabase = Depends(get_db)) -> dict:
    return {"items": await LlmBindingsService(db).list()}


@llm_router.get("/usage")
async def get_llm_usage(db: AsyncDatabase = Depends(get_db)) -> dict:
    return await LlmUsageService(db).summary()


@llm_router.put("/bindings/{purpose}", response_model=LlmBindingResponse)
async def update_binding(
    purpose: LlmBindingPurpose,
    body: LlmBindingUpdate,
    db: AsyncDatabase = Depends(get_db),
) -> LlmBindingResponse:
    return await LlmBindingsService(db).update(purpose, body.selection, body.expected_revision)


@llm_router.get("/catalog")
async def get_catalog() -> dict:
    return {
        "gateway_base_url": settings.LLM_GATEWAY_BASE_URL,
        "models": [LlmModelInfo(**item) for item in GATEWAY_MODELS],
        "gemini_models": [LlmModelInfo(**item) for item in GEMINI_MODELS],
    }


@llm_router.get("/settings", response_model=LlmSettingsResponse)
async def get_settings(db: AsyncDatabase = Depends(get_db)) -> LlmSettingsResponse:
    return await LlmSettingsService(db).get()


@llm_router.put("/settings", response_model=LlmSettingsResponse)
async def put_settings(
    body: LlmSettingsUpdate,
    db: AsyncDatabase = Depends(get_db),
) -> LlmSettingsResponse:
    return await LlmSettingsService(db).update(body)


@llm_router.delete("/settings", response_model=LlmSettingsResponse)
async def reset_settings(db: AsyncDatabase = Depends(get_db)) -> LlmSettingsResponse:
    """Drop the saved connection; agents fall back to the LLM_* environment settings."""
    return await LlmSettingsService(db).reset()


@llm_router.post("/test", response_model=LlmTestResult)
async def test_settings(
    body: LlmSettingsUpdate | None = Body(default=None),
    db: AsyncDatabase = Depends(get_db),
) -> LlmTestResult:
    """Send one tiny completion with the draft (unsaved) or saved settings."""
    connection = await LlmSettingsService(db).draft_connection(body)
    return await probe_connection(connection)


@llm_router.post("/models")
async def list_models(
    body: LlmSettingsUpdate | None = Body(default=None),
    db: AsyncDatabase = Depends(get_db),
) -> dict:
    """Models the key may call, from the gateway's GET /models or Google's models.list."""
    connection = await LlmSettingsService(db).draft_connection(body)
    items = await list_remote_models(connection)
    return {"items": items, "total": len(items)}
