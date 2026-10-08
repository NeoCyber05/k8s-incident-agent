"""Admin routes for choosing the LLM model/endpoint and storing its API key.

Guarded by the integrations admin token: the key is write-only, responses
only ever carry a short hint such as ``sk-…a1b2``.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.integrations.api import authenticate_integrations_admin
from aiops_its.llm.service import (
    GATEWAY_MODELS,
    LlmModelInfo,
    LlmSettingsResponse,
    LlmSettingsService,
    LlmSettingsUpdate,
    LlmTestResult,
    list_remote_models,
    probe_connection,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session

llm_router = APIRouter(
    prefix="/api/v1/llm",
    tags=["llm"],
    dependencies=[Depends(authenticate_integrations_admin)],
)


@llm_router.get("/catalog")
async def get_catalog() -> dict:
    return {
        "gateway_base_url": settings.LLM_GATEWAY_BASE_URL,
        "models": [LlmModelInfo(**item) for item in GATEWAY_MODELS],
    }


@llm_router.get("/settings", response_model=LlmSettingsResponse)
async def get_settings(session: AsyncSession = Depends(get_db_session)) -> LlmSettingsResponse:
    return await LlmSettingsService(session).get()


@llm_router.put("/settings", response_model=LlmSettingsResponse)
async def put_settings(
    body: LlmSettingsUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> LlmSettingsResponse:
    return await LlmSettingsService(session).update(body)


@llm_router.delete("/settings", response_model=LlmSettingsResponse)
async def reset_settings(session: AsyncSession = Depends(get_db_session)) -> LlmSettingsResponse:
    """Drop the saved connection; agents fall back to the LLM_* environment settings."""
    return await LlmSettingsService(session).reset()


@llm_router.post("/test", response_model=LlmTestResult)
async def test_settings(
    body: LlmSettingsUpdate | None = Body(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> LlmTestResult:
    """Send one tiny completion with the draft (unsaved) or saved settings."""
    connection = await LlmSettingsService(session).draft_connection(body)
    return await probe_connection(connection)


@llm_router.post("/models")
async def list_models(
    body: LlmSettingsUpdate | None = Body(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    """Models the key may call, from the gateway's GET /models."""
    connection = await LlmSettingsService(session).draft_connection(body)
    items = await list_remote_models(connection)
    return {"items": items, "total": len(items)}
