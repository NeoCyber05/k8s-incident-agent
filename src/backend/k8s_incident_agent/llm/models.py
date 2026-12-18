"""Single-row store for the operator-selected LLM connection."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

LLM_SETTINGS_ROW_ID = 1


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class LlmSettingsModel:
    id: int = 1
    revision: int = 0
    provider: str = ""
    base_url: str | None = None
    model: str = ""
    timeout_seconds: float = 30.0
    encrypted_api_key: dict[str, Any] | None = None
    api_key_hint: str | None = None
    updated_at: datetime = field(default_factory=utc_now)


@dataclass
class LlmConnectionModel:
    id: str = ""
    name: str = ""
    provider: str = ""
    base_url: str | None = None
    model: str = ""
    timeout_seconds: float = 30.0
    encrypted_api_key: dict[str, Any] | None = None
    api_key_hint: str | None = None
    enabled: bool = True
    revision: int = 1
    last_test: dict[str, Any] | None = None
    model_catalog: dict[str, Any] | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass
class LlmBindingModel:
    purpose: str = ""
    connection_id: str | None = None
    model: str | None = None
    revision: int = 0
    updated_at: datetime = field(default_factory=utc_now)
