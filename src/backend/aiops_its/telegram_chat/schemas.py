"""Transport-neutral contracts for Telegram chat ingestion."""

from __future__ import annotations

from enum import Enum
import re
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class TelegramUpdateState(str, Enum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    RETRYING = "RETRYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class CallbackKind(str, Enum):
    DISCUSS = "discuss"
    ACTION = "action"
    MENU = "menu"
    TARGET = "target"
    INCIDENT = "incident"
    PENDING = "pending"
    ITS = "its"
    INCIDENT_QUICK = "incident_quick"
    UNKNOWN = "unknown"


_ACTION_CALLBACK = re.compile(r"^ac:[A-Za-z0-9_-]{22}$")
_MENU_CALLBACKS = frozenset(
    {"menu:center", "menu:targets", "menu:incidents", "menu:pending", "menu:new", "menu:its"}
)
_TARGET_CALLBACK = re.compile(r"^nav:target:[0-9a-f]{16}$")
_INCIDENT_CALLBACK = re.compile(r"^nav:incident:[0-9a-f-]{36}$")
_PENDING_CALLBACK = re.compile(r"^nav:action:[0-9a-f-]{36}$")
_ITS_CALLBACK = re.compile(r"^nav:its(?:ask)?:[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$")
# One-tap incident buttons under an alert: inc:<fix|advise|rca>:<session uuid>.
_INCIDENT_QUICK_CALLBACK = re.compile(r"^inc:(fix|advise|rca):([0-9a-f-]{36})$")


def parse_incident_quick(data: str) -> tuple[str, str] | None:
    """Return (verb, session_id) for an incident quick-action callback."""
    match = _INCIDENT_QUICK_CALLBACK.match(data)
    if not match:
        return None
    try:
        return match.group(1), str(UUID(match.group(2)))
    except ValueError:
        return None


def classify_callback(data: str) -> CallbackKind:
    if _ACTION_CALLBACK.match(data):
        return CallbackKind.ACTION
    if data in _MENU_CALLBACKS:
        return CallbackKind.MENU
    if _TARGET_CALLBACK.match(data):
        return CallbackKind.TARGET
    if _ITS_CALLBACK.match(data):
        return CallbackKind.ITS
    if parse_incident_quick(data):
        return CallbackKind.INCIDENT_QUICK
    if _INCIDENT_CALLBACK.match(data):
        try:
            UUID(data[len("nav:incident:") :])
            return CallbackKind.INCIDENT
        except ValueError:
            return CallbackKind.UNKNOWN
    if _PENDING_CALLBACK.match(data):
        try:
            UUID(data[len("nav:action:") :])
            return CallbackKind.PENDING
        except ValueError:
            return CallbackKind.UNKNOWN
    if data.startswith("discuss:"):
        try:
            UUID(data[len("discuss:") :])
            return CallbackKind.DISCUSS
        except ValueError:
            return CallbackKind.UNKNOWN
    return CallbackKind.UNKNOWN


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

