"""Read, save and probe the operator-selected LLM connection."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
import litellm
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.llm.models import LLM_SETTINGS_ROW_ID, LlmSettingsModel, utc_now
from k8s_incident_agent.llm.repository import LlmRepository, LlmSettingsDTO
from k8s_incident_agent.llm.runtime import (
    LlmConnection,
    LlmProviderKind,
    environment_connection,
    invalidate_llm_connection_cache,
)
from k8s_incident_agent.llm.secrets import api_key_hint, decrypt_api_key, encrypt_api_key
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import DomainError
from k8s_incident_agent.platform_kernel.observability import get_logger, redact_diagnostics

logger = get_logger("k8s_incident_agent.llm.service")

# Models published by the internal AI gateway (docs §2). /models is authoritative
# per key; this list fills the picker before a key is saved.
GATEWAY_MODELS: list[dict[str, str]] = [
    {"id": "minimax-m3", "name": "MiniMax M3", "vendor": "MiniMaxAI", "kind": "chat"},
    {"id": "gpt-oss-120b", "name": "GPT-OSS 120B", "vendor": "OpenAI", "kind": "chat"},
    {"id": "qwen3-5-122b", "name": "Qwen3.5 122B-A10B", "vendor": "Qwen", "kind": "chat"},
    {"id": "qwen3-6-35b-a3b", "name": "Qwen3.6 35B-A3B", "vendor": "Qwen", "kind": "chat"},
    {"id": "qwen3-4b", "name": "Qwen3 4B", "vendor": "Qwen", "kind": "chat"},
    {"id": "glm-5-2", "name": "GLM-5.2", "vendor": "Z.ai", "kind": "chat"},
    {"id": "glm-5-3-flash", "name": "GLM-5.3 Flash", "vendor": "Z.ai", "kind": "chat"},
    {"id": "bge-m3", "name": "BGE-M3", "vendor": "BAAI", "kind": "embedding"},
]
# Fills the Gemini picker before the key is used to call models.list.
GEMINI_MODELS: list[dict[str, str]] = [
    {"id": "gemini-2.5-flash", "name": "Gemini 2.5 Flash", "vendor": "Google", "kind": "chat"},
    {"id": "gemini-2.5-pro", "name": "Gemini 2.5 Pro", "vendor": "Google", "kind": "chat"},
    {"id": "gemini-2.5-flash-lite", "name": "Gemini 2.5 Flash-Lite", "vendor": "Google", "kind": "chat"},
    {"id": "gemini-2.0-flash", "name": "Gemini 2.0 Flash", "vendor": "Google", "kind": "chat"},
]
GEMINI_API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
_EMBEDDING_MODEL_HINTS = ("bge-", "embed")
_DNS_HINT = (
    "Không phân giải/kết nối được gateway. Nếu chạy trong mạng nội bộ, trỏ "
    "stream-netmind.viettel.vn → 10.255.62.213 trong /etc/hosts (hoặc extra_hosts của container)."
)
_GENERIC_CONNECT_HINT = "Không kết nối được tới endpoint của provider — kiểm tra mạng/proxy và Base URL."


class LlmSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: LlmProviderKind = "openai_compatible"
    base_url: str | None = Field(default=None, max_length=512)
    model: str = Field(min_length=1, max_length=256)
    timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    # Omitted/None keeps the saved key; "" with clear_api_key removes it.
    api_key: str | None = Field(default=None, max_length=512, repr=False)
    clear_api_key: bool = False

    @field_validator("model")
    @classmethod
    def strip_model(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("model must not be blank")
        return value

    @field_validator("base_url")
    @classmethod
    def http_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip().rstrip("/")
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url must be an http(s) URL")
        return value

    @field_validator("api_key")
    @classmethod
    def strip_key(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None

    @model_validator(mode="after")
    def gemini_uses_google_endpoint(self) -> LlmSettingsUpdate:
        # LiteLLM routes gemini/* to Google AI itself; a stray gateway URL would break it.
        if self.provider == "gemini":
            self.base_url = None
        return self


class LlmSettingsResponse(BaseModel):
    source: Literal["database", "environment"]
    provider: LlmProviderKind
    base_url: str | None
    model: str
    timeout_seconds: float
    api_key_configured: bool
    api_key_hint: str | None
    revision: int
    updated_at: datetime | None
    environment_model: str
    gateway_base_url: str


class LlmTestResult(BaseModel):
    ok: bool
    model: str
    latency_ms: int
    reply: str | None = None
    error: str | None = None


class LlmModelInfo(BaseModel):
    id: str
    name: str
    vendor: str | None = None
    kind: Literal["chat", "embedding"] = "chat"


def connection_from_row(row: LlmSettingsModel | LlmSettingsDTO) -> LlmConnection:
    api_key: str | None = None
    if row.encrypted_api_key:
        try:
            api_key = decrypt_api_key(row.encrypted_api_key)
        except Exception as exc:  # Rotated/missing LLM_SECRET_KEY: surface as 401 instead of crashing agents.
            logger.error("Saved LLM API key could not be decrypted: %s", type(exc).__name__)
    return LlmConnection(
        provider=row.provider,  # type: ignore[arg-type]
        model=row.model,
        api_key=api_key,
        base_url=row.base_url,
        timeout_seconds=float(row.timeout_seconds),
        source="database",
    )


def _explain_failure(exc: Exception, provider: LlmProviderKind = "openai_compatible") -> str:
    if isinstance(exc, litellm.AuthenticationError):
        return "401 Unauthorized: API key sai, hết hạn, bị khoá hoặc không được phép dùng model này."
    if isinstance(exc, litellm.NotFoundError):
        return "404: Model ID không tồn tại trên provider — kiểm tra lại đúng ID."
    if isinstance(exc, litellm.RateLimitError):
        return "429: Key đã vượt hạn mức/budget."
    if isinstance(exc, (litellm.APIConnectionError, httpx.ConnectError)):
        return _DNS_HINT if provider == "openai_compatible" else _GENERIC_CONNECT_HINT
    if isinstance(exc, (litellm.Timeout, httpx.TimeoutException)):
        return "Hết thời gian chờ phản hồi từ model."
    return redact_diagnostics(f"{type(exc).__name__}: {exc}")[:500]


class LlmSettingsService:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.repo = LlmRepository(session)

    async def _row(self, *, lock: bool = False) -> LlmSettingsModel | LlmSettingsDTO | None:
        return await self.repo.get_settings(for_update=lock)

    async def get(self) -> LlmSettingsResponse:
        row = await self._row()
        common = {
            "environment_model": settings.LLM_MODEL,
            "gateway_base_url": settings.LLM_GATEWAY_BASE_URL,
        }
        if row is None:
            env = environment_connection()
            return LlmSettingsResponse(
                source="environment",
                provider=env.provider,
                base_url=env.base_url,
                model=env.model,
                timeout_seconds=env.timeout_seconds,
                api_key_configured=bool(env.api_key and env.api_key != "fake-key"),
                api_key_hint=None,
                revision=0,
                updated_at=None,
                **common,
            )
        return LlmSettingsResponse(
            source="database",
            provider=row.provider,  # type: ignore[arg-type]
            base_url=row.base_url,
            model=row.model,
            timeout_seconds=float(row.timeout_seconds),
            api_key_configured=bool(row.encrypted_api_key),
            api_key_hint=row.api_key_hint,
            revision=int(row.revision),
            updated_at=row.updated_at,
            **common,
        )

    async def update(self, body: LlmSettingsUpdate) -> LlmSettingsResponse:
        if body.provider == "openai_compatible" and not body.base_url:
            raise DomainError("base_url là bắt buộc với provider OpenAI-compatible")
        row = await self._row(lock=True)
        if row is not None and row.provider != body.provider and not body.api_key and row.encrypted_api_key:
            # A key issued by one provider is never valid for another; don't silently carry it over.
            if not body.clear_api_key:
                raise DomainError("Đổi provider cần nhập API key mới của provider đó")

        enc_key = row.encrypted_api_key if row else None
        hint = row.api_key_hint if row else None
        if body.api_key:
            enc_key = encrypt_api_key(body.api_key)
            hint = api_key_hint(body.api_key)
        elif body.clear_api_key:
            enc_key = None
            hint = None

        saved = await self.repo.save_settings(
            provider=body.provider,
            base_url=body.base_url,
            model=body.model,
            timeout_seconds=body.timeout_seconds,
            encrypted_api_key=enc_key,
            api_key_hint=hint,
        )
        invalidate_llm_connection_cache()
        logger.info("LLM settings saved: provider=%s model=%s revision=%s", saved.provider, saved.model, saved.revision)
        return await self.get()

    async def reset(self) -> LlmSettingsResponse:
        await self.repo.reset_settings()
        invalidate_llm_connection_cache()
        return await self.get()

    async def draft_connection(self, body: LlmSettingsUpdate | None) -> LlmConnection:
        """The connection a save of ``body`` would produce; a missing key reuses the saved one."""
        row = await self._row()
        saved = connection_from_row(row) if row is not None else environment_connection()
        if body is None:
            return saved
        api_key = body.api_key
        if api_key is None and not body.clear_api_key:
            same_provider = saved.source == "database" and saved.provider == body.provider
            api_key = saved.api_key if same_provider else None
        return replace(
            saved,
            provider=body.provider,
            base_url=body.base_url,
            model=body.model,
            timeout_seconds=body.timeout_seconds,
            api_key=api_key,
        )


async def probe_connection(connection: LlmConnection) -> LlmTestResult:
    started = time.perf_counter()
    try:
        response = await litellm.acompletion(
            **connection.completion_kwargs(),
            messages=[{"role": "user", "content": "ping — reply with one word"}],
            max_tokens=16,
            timeout=min(connection.timeout_seconds, 60.0),
        )
        reply = (response.choices[0].message.content or "").strip()
        return LlmTestResult(
            ok=True,
            model=connection.model,
            latency_ms=int((time.perf_counter() - started) * 1000),
            reply=reply[:200] or None,
        )
    except Exception as exc:
        return LlmTestResult(
            ok=False,
            model=connection.model,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=_explain_failure(exc, connection.provider),
        )


def _raise_for_listing_status(response: httpx.Response) -> None:
    if response.status_code in {401, 403}:
        raise DomainError(
            f"{response.status_code}: API key sai, hết hạn, bị khoá hoặc không có quyền liệt kê model.",
            status_code=502,
        )
    if response.status_code >= 400:
        raise DomainError(f"Provider trả về HTTP {response.status_code}", status_code=502)


async def list_remote_models(connection: LlmConnection) -> list[LlmModelInfo]:
    """Models the connection's key may call, from the provider's own model-listing API."""
    if not connection.api_key:
        raise DomainError("Cần API key để lấy danh sách model")
    if connection.provider == "gemini":
        return await _list_gemini_models(connection)
    base_url = connection.completion_kwargs()["base_url"]
    if connection.provider not in {"openai_compatible", "openrouter"} or not base_url:
        raise DomainError("Chỉ lấy được danh sách model từ endpoint OpenAI-compatible hoặc Gemini")
    known = {item["id"]: item for item in GATEWAY_MODELS}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{base_url.rstrip('/')}/models",
                headers={"Authorization": f"Bearer {connection.api_key}"},
            )
    except httpx.HTTPError as exc:
        raise DomainError(_explain_failure(exc, connection.provider), status_code=502) from exc
    _raise_for_listing_status(response)
    payload: Any = response.json()
    items = payload.get("data", []) if isinstance(payload, dict) else []
    models: list[LlmModelInfo] = []
    for item in items:
        model_id = str(item.get("id", "")).strip() if isinstance(item, dict) else ""
        if not model_id:
            continue
        if connection.provider == "openrouter":
            architecture = item.get("architecture") or {}
            output_modalities = architecture.get("output_modalities", [])
            if output_modalities and "text" not in output_modalities:
                continue
        meta = known.get(model_id, {})
        kind = meta.get("kind") or (
            "embedding" if any(hint in model_id.lower() for hint in _EMBEDDING_MODEL_HINTS) else "chat"
        )
        models.append(
            LlmModelInfo(
                id=model_id,
                name=(item.get("name") or model_id) if connection.provider == "openrouter" else meta.get("name", model_id),
                vendor=model_id.split("/", 1)[0] if connection.provider == "openrouter" else meta.get("vendor") or item.get("owned_by"),
                kind=kind,  # type: ignore[arg-type]
            )
        )
    return sorted(models, key=lambda model: (model.kind != "chat", model.id))


async def _list_gemini_models(connection: LlmConnection) -> list[LlmModelInfo]:
    """Google AI ``models.list``: keep models that can chat (generateContent) or embed."""
    models: dict[str, LlmModelInfo] = {}
    page_token: str | None = None
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for _ in range(20):  # Hard stop on a misbehaving pager.
                params: dict[str, Any] = {"pageSize": 1000}
                if page_token:
                    params["pageToken"] = page_token
                response = await client.get(
                    f"{GEMINI_API_BASE_URL}/models",
                    params=params,
                    headers={"x-goog-api-key": connection.api_key or ""},
                )
                if response.status_code == 400:
                    # Google answers an invalid key with 400 API_KEY_INVALID.
                    raise DomainError("400: API key Gemini không hợp lệ.", status_code=502)
                _raise_for_listing_status(response)
                payload: Any = response.json()
                for item in payload.get("models", []) if isinstance(payload, dict) else []:
                    if not isinstance(item, dict):
                        continue
                    model_id = str(item.get("name", "")).removeprefix("models/").strip()
                    methods = item.get("supportedGenerationMethods") or []
                    if not model_id or not ({"generateContent", "embedContent"} & set(methods)):
                        continue
                    models[model_id] = LlmModelInfo(
                        id=model_id,
                        name=str(item.get("displayName") or model_id),
                        vendor="Google",
                        kind="chat" if "generateContent" in methods else "embedding",
                    )
                page_token = payload.get("nextPageToken") if isinstance(payload, dict) else None
                if not page_token:
                    break
    except httpx.HTTPError as exc:
        raise DomainError(_explain_failure(exc, connection.provider), status_code=502) from exc
    return sorted(models.values(), key=lambda model: (model.kind != "chat", model.id))
