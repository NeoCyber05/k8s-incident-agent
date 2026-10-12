"""Public selection and execution metadata contracts for configured LLM use."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from aiops_its.llm.runtime import LlmConnection

LlmPurpose = Literal["assistant", "rca", "agent"]
LlmBindingPurpose = Literal["default", "assistant", "rca", "agent"]
LlmProviderKind = Literal["openai_compatible", "gemini", "litellm"]
LlmSelectionSource = Literal["session", "purpose", "default", "legacy", "environment", "explicit"]
LlmInvocationStatus = Literal["not_called", "attempted", "responded"]


class LlmSelection(BaseModel):
    """A safe reference to a saved connection and optional model ID; never a credential."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    connection_id: str = Field(min_length=1, max_length=36)
    model: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("connection_id")
    @classmethod
    def validate_connection_id(cls, value: str) -> str:
        normalized = str(UUID(value.strip()))
        if normalized != value.strip().lower():
            raise ValueError("connection_id must be a canonical UUID")
        return normalized

    @field_validator("model")
    @classmethod
    def normalize_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("model must not be blank")
        return normalized


class LlmExecutionSnapshot(BaseModel):
    """Credential-free record of the connection resolved for a single run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    purpose: LlmPurpose
    connection_id: str | None = Field(default=None, max_length=36)
    connection_name: str = Field(min_length=1, max_length=80)
    provider: LlmProviderKind
    requested_model: str = Field(min_length=1, max_length=256)
    response_models: list[str] = Field(default_factory=list, max_length=16)
    selection_source: LlmSelectionSource
    connection_revision: int | None = Field(default=None, ge=0)
    binding_revision: int | None = Field(default=None, ge=0)
    session_revision: int | None = Field(default=None, ge=0)
    resolved_at: datetime
    invocation_status: LlmInvocationStatus = "not_called"

    @field_validator("connection_id")
    @classmethod
    def validate_optional_connection_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = str(UUID(value.strip()))
        if normalized != value.strip().lower():
            raise ValueError("connection_id must be a canonical UUID")
        return normalized

    @field_validator("response_models")
    @classmethod
    def normalize_response_models(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            model = value.strip()[:256]
            if model and model not in normalized:
                normalized.append(model)
            if len(normalized) == 16:
                break
        return normalized

    @field_validator("resolved_at")
    @classmethod
    def require_aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("resolved_at must be timezone-aware")
        return value


@dataclass(frozen=True)
class ResolvedLlm:
    """Backend-only connection credentials paired with a safe public snapshot."""

    connection: LlmConnection
    snapshot: LlmExecutionSnapshot
