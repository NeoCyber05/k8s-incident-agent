"""Transport-neutral contracts for Telegram chat ingestion."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator


class TelegramUpdateState(str, Enum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    RETRYING = "RETRYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class TelegramInboundMessage(BaseModel):
    update_id: int = Field(ge=0)
    message_id: int = Field(ge=0)
    chat_id: int
    user_id: int
    text: str = Field(min_length=1, max_length=8_000)
    username: str | None = Field(default=None, max_length=128)

    @field_validator("text")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("text must not be blank")
        return normalized
