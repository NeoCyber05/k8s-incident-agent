"""Saved, independently keyed LLM connection profiles."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pymongo.asynchronous.database import AsyncDatabase
from k8s_incident_agent.llm.models import LlmBindingModel, LlmConnectionModel
from k8s_incident_agent.llm.repository import LlmConnectionDTO, LlmRepository
from k8s_incident_agent.llm.runtime import LlmConnection, LlmProviderKind, OPENROUTER_BASE_URL, invalidate_llm_connection_cache
from k8s_incident_agent.llm.secrets import api_key_hint, decrypt_api_key, encrypt_api_key
from k8s_incident_agent.platform_kernel.errors import DomainError, NotFoundError


def _normalize_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("base_url must be an http(s) URL")
    return value


class LlmConnectionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: LlmProviderKind
    base_url: str | None = Field(default=None, max_length=512)
    model: str = Field(min_length=1, max_length=256)
    timeout_seconds: float = Field(default=60, gt=0, le=600)
    api_key: str | None = Field(default=None, max_length=512, repr=False)
    clear_api_key: bool = False

    @field_validator("model")
    @classmethod
    def clean_model(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("model must not be blank")
        return value

    @field_validator("base_url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return _normalize_url(value)

    @field_validator("api_key")
    @classmethod
    def clean_key(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @model_validator(mode="after")
    def validate_provider(self):
        if self.provider == "gemini":
            self.base_url = None
        elif self.provider == "openrouter":
            self.base_url = self.base_url or OPENROUTER_BASE_URL
        elif self.provider == "openai_compatible" and not self.base_url:
            raise ValueError("base_url là bắt buộc với Custom Gateway")
        return self


class LlmConnectionCreate(LlmConnectionDraft):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class LlmConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, min_length=1, max_length=256)
    timeout_seconds: float | None = Field(default=None, gt=0, le=600)
    api_key: str | None = Field(default=None, max_length=512, repr=False)
    clear_api_key: bool = False
    enabled: bool | None = None

    @field_validator("name", "model")
    @classmethod
    def clean_optional_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("value must not be blank")
        return value

    @field_validator("base_url")
    @classmethod
    def valid_optional_url(cls, value: str | None) -> str | None:
        return _normalize_url(value)


class LlmConnectionResponse(BaseModel):
    id: str
    name: str
    provider: LlmProviderKind
    base_url: str | None
    model: str
    timeout_seconds: float
    enabled: bool
    revision: int
    api_key_configured: bool
    api_key_hint: str | None
    last_test: dict[str, Any] | None
    model_catalog: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, row: LlmConnectionModel | LlmConnectionDTO) -> "LlmConnectionResponse":
        return cls(
            id=row.id, name=row.name, provider=row.provider, base_url=row.base_url,
            model=row.model, timeout_seconds=float(row.timeout_seconds), enabled=row.enabled,
            revision=int(row.revision), api_key_configured=bool(row.encrypted_api_key),
            api_key_hint=row.api_key_hint, last_test=row.last_test, model_catalog=row.model_catalog,
            created_at=row.created_at, updated_at=row.updated_at,
        )


class LlmDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: str | None = None
    expected_revision: int | None = Field(default=None, ge=1)
    draft: LlmConnectionDraft


class LlmModelDiscoveryDraft(LlmConnectionDraft):
    """Listing models needs credentials and endpoint, but no selected model."""

    model: str = Field(default="", max_length=256)

    @field_validator("model")
    @classmethod
    def clean_model(cls, value: str) -> str:
        return value.strip()


class LlmModelDiscoveryRequest(LlmDraftRequest):
    draft: LlmModelDiscoveryDraft


class LlmConnectionsService:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.repo = LlmRepository(session)

    async def list(self) -> list[LlmConnectionResponse]:
        rows = await self.repo.list_connections()
        return [LlmConnectionResponse.from_model(row) for row in rows]

    async def _get(self, connection_id: str, *, lock: bool = False) -> LlmConnectionModel | LlmConnectionDTO:
        row = await self.repo.get_connection(connection_id, for_update=lock)
        if row is None:
            raise NotFoundError("Không tìm thấy kết nối AI")
        return row

    async def create(self, body: LlmConnectionCreate) -> LlmConnectionResponse:
        if not body.api_key:
            raise DomainError("Cần nhập API key cho kết nối mới")
        row = await self.repo.create_connection(
            name=body.name,
            provider=body.provider,
            base_url=body.base_url,
            model=body.model,
            timeout_seconds=body.timeout_seconds,
            encrypted_api_key=encrypt_api_key(body.api_key),
            api_key_hint=api_key_hint(body.api_key),
            enabled=True,
        )
        invalidate_llm_connection_cache()
        return LlmConnectionResponse.from_model(row)

    async def update(self, connection_id: str, body: LlmConnectionUpdate) -> LlmConnectionResponse:
        row = await self._get(connection_id, lock=True)
        if int(row.revision) != body.expected_revision:
            raise DomainError("Cấu hình đã được cập nhật ở nơi khác. Hãy tải lại trước khi lưu.", 409)
        changes = body.model_dump(exclude={"expected_revision", "api_key", "clear_api_key"}, exclude_unset=True)
        new_enabled = changes.get("enabled", row.enabled)
        if row.enabled and not new_enabled:
            ref_count = await self.repo.count_connection_references(row.id)
            if ref_count > 0:
                raise DomainError("Kết nối đang được binding hoặc cuộc chat sử dụng; hãy đổi cấu hình trước.", 409)
        if "base_url" in changes:
            if row.provider == "gemini":
                changes["base_url"] = None
            elif row.provider == "openrouter":
                changes["base_url"] = changes["base_url"] or OPENROUTER_BASE_URL
            elif row.provider == "openai_compatible" and not changes["base_url"]:
                raise DomainError("base_url là bắt buộc với Custom Gateway")
        if body.api_key:
            changes["encrypted_api_key"] = encrypt_api_key(body.api_key)
            changes["api_key_hint"] = api_key_hint(body.api_key)
        elif body.clear_api_key:
            changes["encrypted_api_key"] = None
            changes["api_key_hint"] = None
        changes["last_test"] = None

        updated = await self.repo.update_connection(
            connection_id,
            expected_revision=body.expected_revision,
            updates=changes,
        )
        invalidate_llm_connection_cache()
        return LlmConnectionResponse.from_model(updated)

    async def draft_connection(self, body: LlmDraftRequest) -> LlmConnection:
        draft = body.draft
        api_key = draft.api_key
        if body.connection_id:
            row = await self._get(body.connection_id)
            if body.expected_revision is None or body.expected_revision != int(row.revision):
                raise DomainError("Kết nối đã thay đổi; hãy tải lại trước khi kiểm tra.", 409)
            if row.provider != draft.provider:
                raise DomainError("Provider của kết nối không thể thay đổi")
            if api_key is None and not draft.clear_api_key and row.encrypted_api_key:
                api_key = self._decrypt(row)
        if not api_key and not draft.clear_api_key:
            raise DomainError("Cần API key để kiểm tra kết nối")
        return LlmConnection(
            provider=draft.provider, model=draft.model, api_key=api_key,
            base_url=draft.base_url, timeout_seconds=draft.timeout_seconds, source="explicit",
        )

    @staticmethod
    def _decrypt(row: LlmConnectionModel | LlmConnectionDTO) -> str:
        try:
            return decrypt_api_key(row.encrypted_api_key)
        except Exception as exc:
            raise DomainError("Không thể giải mã API key đã lưu; kiểm tra LLM_SECRET_KEY.", 503) from exc

    async def probe(self, connection_id: str, model: str | None, expected_revision: int):
        from k8s_incident_agent.llm.service import probe_connection

        row = await self._get(connection_id)
        if int(row.revision) != expected_revision:
            raise DomainError("Kết nối đã thay đổi; hãy tải lại trước khi kiểm tra.", 409)
        connection = self.to_connection(row, model=model)
        result = await probe_connection(connection)
        last_test = {
            "tested_revision": expected_revision, "tested_model": connection.model,
            "tested_at": datetime.now(timezone.utc).isoformat(), "ok": result.ok,
            "latency_ms": result.latency_ms, "error": result.error,
        }
        await self.repo.record_connection_test(connection_id, expected_revision, last_test)
        return result

    async def models(self, connection_id: str):
        from k8s_incident_agent.llm.service import list_remote_models

        row = await self._get(connection_id)
        models = await list_remote_models(self.to_connection(row))
        catalog = {
            "connection_revision": int(row.revision),
            "items": [item.model_dump() for item in models],
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        await self.repo.record_connection_catalog(connection_id, int(row.revision), catalog)
        return models

    def to_connection(self, row: LlmConnectionModel | LlmConnectionDTO, *, model: str | None = None) -> LlmConnection:
        if not row.enabled:
            raise DomainError("Kết nối AI đang bị tắt", 409)
        return LlmConnection(
            provider=row.provider, model=model or row.model, api_key=self._decrypt(row) if row.encrypted_api_key else None,
            base_url=row.base_url, timeout_seconds=float(row.timeout_seconds), source="database",
        )
