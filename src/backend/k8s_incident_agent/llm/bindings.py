"""System purpose-to-connection bindings with optimistic revisions."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.llm.contracts import LlmBindingPurpose, LlmSelection
from k8s_incident_agent.llm.models import LLM_SETTINGS_ROW_ID, LlmBindingModel, LlmConnectionModel, LlmSettingsModel
from k8s_incident_agent.llm.repository import LlmBindingDTO, LlmConnectionDTO, LlmRepository, LlmSettingsDTO
from k8s_incident_agent.llm.runtime import environment_connection, invalidate_llm_connection_cache
from k8s_incident_agent.platform_kernel.errors import DomainError, NotFoundError


class LlmBindingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    selection: LlmSelection | None


class LlmBindingResponse(BaseModel):
    purpose: LlmBindingPurpose
    selection: LlmSelection | None
    revision: int
    updated_at: datetime
    connection_name: str | None = None
    provider: str | None = None
    effective_model: str | None = None
    inherits_from: Literal["default", "legacy", "environment"] | None = None


PURPOSES: tuple[LlmBindingPurpose, ...] = ("default", "assistant", "rca", "agent")


class LlmBindingsService:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.repo = LlmRepository(session)

    async def _ensure_rows(self) -> list[LlmBindingModel | LlmBindingDTO]:
        return await self.repo.ensure_bindings()

    async def list(self) -> list[LlmBindingResponse]:
        rows = await self._ensure_rows()
        default_binding = next(row for row in rows if row.purpose == "default")
        default_profile = await self.repo.get_connection(default_binding.connection_id) if default_binding.connection_id else None
        legacy = await self.repo.get_settings()
        fallback = environment_connection()
        result: list[LlmBindingResponse] = []
        for row in rows:
            profile = await self.repo.get_connection(row.connection_id) if row.connection_id else None
            inherits = None
            if row.connection_id is None:
                inherits = ("legacy" if legacy else "environment") if row.purpose == "default" else "default"
                if row.purpose != "default":
                    profile = default_profile
            if profile:
                effective_model = row.model if row.connection_id and row.model else profile.model
                connection_name = profile.name
                provider = profile.provider
            elif row.purpose == "default" and legacy:
                effective_model = legacy.model
                connection_name = "AI Gateway"
                provider = legacy.provider
            elif row.purpose != "default" and default_binding.connection_id is None and legacy:
                effective_model = legacy.model
                connection_name = "AI Gateway"
                provider = legacy.provider
            else:
                effective_model = fallback.model
                connection_name = "Môi trường"
                provider = fallback.provider
            result.append(LlmBindingResponse(
                purpose=row.purpose, selection=(LlmSelection(connection_id=row.connection_id, model=row.model)
                    if row.connection_id else None), revision=int(row.revision), updated_at=row.updated_at,
                connection_name=connection_name,
                provider=provider,
                effective_model=effective_model,
                inherits_from=inherits,
            ))
        return result

    async def update(
        self,
        purpose: LlmBindingPurpose,
        selection: LlmSelection | None,
        expected_revision: int,
    ) -> LlmBindingResponse:
        if purpose not in PURPOSES:
            raise DomainError("Không hỗ trợ chức năng AI này", 404)
        await self._ensure_rows()
        if selection is not None:
            profile = await self.repo.get_connection(selection.connection_id)
            if profile is None:
                raise NotFoundError("Không tìm thấy kết nối AI")
            if not profile.enabled:
                raise DomainError("Không thể gán kết nối đang bị tắt", 409)
        await self.repo.update_binding(
            purpose=purpose,
            connection_id=selection.connection_id if selection else None,
            model=selection.model if selection else None,
            expected_revision=expected_revision,
        )
        invalidate_llm_connection_cache()
        return next(item for item in await self.list() if item.purpose == purpose)
