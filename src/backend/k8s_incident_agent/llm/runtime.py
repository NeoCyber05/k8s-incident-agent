"""Resolve which LLM endpoint, model and key every agent call should use.

The operator-saved row in ``llm_settings`` wins; without one (or if the
database is unreachable) the ``LLM_*`` environment settings are used, so
existing deployments keep working unchanged. API and worker processes each
cache the row for ``LLM_CONFIG_CACHE_SECONDS``, so a UI change reaches the
RCA and chat workers within a few seconds without restarts.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, replace
from typing import Any, Literal

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.llm.runtime")

LlmProviderKind = Literal["openai_compatible", "gemini", "openrouter", "litellm"]
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_DB_READ_TIMEOUT_SECONDS = 3.0
_GEMINI_PREFIX = "gemini/"


@dataclass(frozen=True)
class LlmConnection:
    provider: LlmProviderKind
    model: str
    api_key: str | None
    base_url: str | None
    timeout_seconds: float
    source: Literal["database", "environment", "explicit"]

    @property
    def litellm_model(self) -> str:
        """Bare model IDs get the LiteLLM route of their provider (``openai/`` or ``gemini/``)."""
        if self.provider == "openrouter":
            # The API slug may itself start with openrouter/ (auto, free).
            # LiteLLM removes only this outer routing prefix.
            return f"openrouter/{self.model}"
        if self.provider == "openai_compatible" and not self.model.startswith("openai/"):
            return f"openai/{self.model}"
        if self.provider == "gemini":
            bare = self.model.removeprefix("models/")
            return bare if bare.startswith(_GEMINI_PREFIX) else f"{_GEMINI_PREFIX}{bare}"
        return self.model

    def completion_kwargs(self) -> dict[str, Any]:
        base_url = self.base_url or (OPENROUTER_BASE_URL if self.provider == "openrouter" else None)
        return {"model": self.litellm_model, "api_key": self.api_key, "base_url": base_url}


def environment_connection() -> LlmConnection:
    return LlmConnection(
        provider="litellm",
        model=settings.LLM_MODEL,
        api_key=settings.LLM_API_KEY,
        base_url=settings.LLM_BASE_URL,
        timeout_seconds=settings.LLM_TIMEOUT_SECONDS,
        source="environment",
    )


_cache: tuple[float, LlmConnection] | None = None


def invalidate_llm_connection_cache() -> None:
    global _cache
    _cache = None


async def _load_from_database() -> LlmConnection | None:
    from k8s_incident_agent.llm.service import connection_from_row
    from k8s_incident_agent.llm.models import LLM_SETTINGS_ROW_ID, LlmSettingsModel
    from k8s_incident_agent.platform_kernel.database import get_session_factory

    async with get_session_factory()() as session:
        row = await session.get(LlmSettingsModel, LLM_SETTINGS_ROW_ID)
        return connection_from_row(row) if row is not None else None


async def resolve_llm_connection() -> LlmConnection:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < settings.LLM_CONFIG_CACHE_SECONDS:
        return _cache[1]
    try:
        connection = await asyncio.wait_for(_load_from_database(), _DB_READ_TIMEOUT_SECONDS)
    except Exception as exc:  # DB down or table not migrated yet: keep agents running on env config.
        logger.warning("LLM settings unavailable, using environment config: %s", type(exc).__name__)
        connection = None
    resolved = connection or environment_connection()
    _cache = (now, resolved)
    return resolved


async def resolve_llm_for(
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: float | None = None,
) -> LlmConnection:
    """Explicit constructor arguments pin the call to env-style config; otherwise use the saved one."""
    if model or api_key or base_url:
        env = environment_connection()
        connection = replace(
            env,
            model=model or env.model,
            api_key=api_key or env.api_key,
            base_url=base_url or env.base_url,
            source="explicit",
        )
    else:
        connection = await resolve_llm_connection()
    return replace(connection, timeout_seconds=timeout) if timeout else connection
