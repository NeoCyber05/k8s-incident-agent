"""Persistence models for Telegram action cards and callbacks."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import secrets
from typing import Any
import uuid


def _generate_callback_token_id() -> str:
    """Generate a 128-bit random base64url string (22 characters)."""
    return secrets.token_urlsafe(16)


class CallbackIntent(str, Enum):
    VIEW_DETAIL = "VIEW_DETAIL"
    APPROVE_BEGIN = "APPROVE_BEGIN"
    APPROVE_CONFIRM = "APPROVE_CONFIRM"
    APPROVE_CANCEL = "APPROVE_CANCEL"
    REJECT_BEGIN = "REJECT_BEGIN"
    REJECT_REASON = "REJECT_REASON"


@dataclass
class TelegramActionCardModel:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    action_request_id: str = ""
    session_id: str | None = None
    chat_id: int = 0
    message_id: int | None = None
    reply_to_message_id: int | None = None
    desired_action_lock_version: int = 0
    rendered_action_lock_version: int = -1
    rendered_state: str | None = None
    delivery_state: str = "PENDING"
    available_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    claimed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    claim_token: str | None = None
    claimed_by: str | None = None
    attempt_count: int = 0
    last_error_code: str | None = None
    last_error_message: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class TelegramActionCallbackModel:
    id: str = field(default_factory=_generate_callback_token_id)
    card_id: str = ""
    intent: str = ""
    bound_user_id: int | None = None
    reason_code: str | None = None
    prompt_message_id: int | None = None
    expires_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    consumed_at: datetime | None = None
    action_fingerprint_snapshot: str = ""
    card_message_id_snapshot: int | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
