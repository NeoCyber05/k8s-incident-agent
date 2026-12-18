"""Persistence models for Telegram ingress and chat history."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from k8s_incident_agent.telegram_chat.schemas import TelegramUpdateState


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class TelegramChatUpdateModel:
    update_id: int = 0
    message_id: int | None = None
    chat_id: int = 0
    user_id: int = 0
    username: str | None = None
    text: str | None = None
    state: str = TelegramUpdateState.QUEUED.value
    attempts: int = 0
    available_at: datetime = field(default_factory=utc_now)
    claimed_at: datetime | None = None
    completed_at: datetime | None = None
    run_id: str | None = None
    last_error_code: str | None = None
    reply_to_message_id: int | None = None
    callback_query_id: str | None = None
    callback_data: str | None = None
    session_id: str | None = None
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class TelegramChatMessageModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    chat_id: int = 0
    user_id: int = 0
    role: str = ""
    content: str = ""
    source_update_id: int | None = None
    run_id: str | None = None
    session_id: str | None = None
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class TelegramToolMessageModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    update_id: int = 0
    tool_call_id: str = ""
    telegram_message_id: str = ""
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class TelegramChatTargetModel:
    chat_id: int = 0
    user_id: int = 0
    target_id: str = ""
    adhoc_session_id: str | None = None
    updated_at: datetime = field(default_factory=utc_now)
