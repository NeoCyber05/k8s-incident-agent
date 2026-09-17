"""Transport-neutral contracts for Telegram chat ingestion."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, model_validator


class TelegramUpdateState(str, Enum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    RETRYING = "RETRYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class TelegramInboundUpdate(BaseModel):
    update_id: int = Field(ge=0)
    message_id: int | None = Field(default=None, ge=0)
    chat_id: int
    user_id: int
    username: str | None = Field(default=None, max_length=128)
    text: str | None = Field(default=None, max_length=8_000)
    reply_to_message_id: int | None = Field(default=None, ge=0)
    callback_query_id: str | None = Field(default=None, max_length=128)
    callback_data: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_content_payload(self) -> TelegramInboundUpdate:
        has_text = bool(self.text and self.text.strip())
        has_callback = bool(self.callback_query_id and self.callback_data)
        if has_text == has_callback:
            raise ValueError(
                "Exactly one of nonblank text or (callback_query_id + callback_data) must be present"
            )
        if self.text is not None:
            self.text = self.text.strip()
        return self


TelegramInboundMessage = TelegramInboundUpdate
