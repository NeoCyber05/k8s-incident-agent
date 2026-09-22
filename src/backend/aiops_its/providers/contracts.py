"""Provider-neutral invocation contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any, Generic, Mapping, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProviderCapability(str, Enum):
    HEALTH_CHECK = "health.check"
    METRICS_QUERY_RANGE = "metrics.query_range"
    LOGS_QUERY_RANGE = "logs.query_range"
    NOTIFY_TELEGRAM_SEND = "notify.telegram.send"
    NOTIFY_ONCALL_SEND = "notify.oncall.send"


class ProviderErrorCode(str, Enum):
    INVALID_CONFIG = "invalid_config"
    AUTH_FAILED = "auth_failed"
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    PROTOCOL_MISMATCH = "protocol_mismatch"
    DISABLED = "disabled"
    NOT_INSTALLED = "not_installed"
    DEPENDENCY_FAILED = "dependency_failed"
    INTERNAL = "internal"


_SENSITIVE_METADATA_KEY = re.compile(
    r"(?:authorization|api[-_]?key|cookie|credential|password|secret|token)",
    re.IGNORECASE,
)


def redact_provider_metadata(value: Mapping[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, item in value.items():
        normalized_key = str(key)[:128]
        if _SENSITIVE_METADATA_KEY.search(normalized_key):
            safe[normalized_key] = "[REDACTED]"
        elif isinstance(item, Mapping):
            safe[normalized_key] = redact_provider_metadata(item)
        elif isinstance(item, (list, tuple)):
            safe[normalized_key] = [
                redact_provider_metadata(child) if isinstance(child, Mapping) else str(child)[:512]
                for child in item[:100]
            ]
        elif item is None or isinstance(item, (bool, int, float)):
            safe[normalized_key] = item
        else:
            safe[normalized_key] = str(item)[:512]
    return safe


class ProviderError(Exception):
    """A provider failure whose attached metadata is safe to log."""

    def __init__(
        self,
        *,
        provider_id: str,
        code: ProviderErrorCode,
        message: str,
        retryable: bool = False,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.code = code
        self.retryable = retryable
        self.redacted_metadata = redact_provider_metadata(metadata or {})

    def __repr__(self) -> str:
        return (
            f"ProviderError(provider_id={self.provider_id!r}, code={self.code.value!r}, "
            f"retryable={self.retryable!r}, message={str(self)!r}, "
            f"redacted_metadata={self.redacted_metadata!r})"
        )


class _FrozenContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class InvocationContext(_FrozenContract):
    invocation_id: str = Field(min_length=1, max_length=128)
    correlation_id: str = Field(min_length=1, max_length=128)
    deadline_at: datetime
    tenant_id: str | None = Field(default=None, min_length=1, max_length=128)
    actor_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("deadline_at")
    @classmethod
    def deadline_must_include_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("deadline_at must be timezone-aware")
        return value

    def remaining_seconds(self, now: datetime | None = None) -> float:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return max(0.0, (self.deadline_at - current).total_seconds())


ResultT = TypeVar("ResultT")
RequestT = TypeVar("RequestT", contravariant=True)
ResponseT = TypeVar("ResponseT", covariant=True)


class ProviderResult(_FrozenContract, Generic[ResultT]):
    provider_id: str = Field(min_length=1, max_length=128)
    value: ResultT
    latency_ms: int = Field(ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class Provider(Protocol[RequestT, ResponseT]):
    @property
    def provider_id(self) -> str: ...

    @property
    def capabilities(self) -> frozenset[ProviderCapability]: ...

    async def invoke(
        self,
        request: RequestT,
        context: InvocationContext,
    ) -> ProviderResult[ResponseT]: ...
