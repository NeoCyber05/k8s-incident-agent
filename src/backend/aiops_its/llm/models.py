"""Single-row store for the operator-selected LLM connection."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.platform_kernel.database import Base

LLM_SETTINGS_ROW_ID = 1


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class LlmSettingsModel(Base):
    __tablename__ = "llm_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    model: Mapped[str] = mapped_column(String(256), nullable=False)
    timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    # AES-256-GCM payload (see providers.security); never returned by the API.
    encrypted_api_key: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    api_key_hint: Mapped[str | None] = mapped_column(String(16), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
