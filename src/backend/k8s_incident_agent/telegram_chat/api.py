"""Authenticated HTTPS ingress for Telegram Bot API updates on MongoDB."""

from __future__ import annotations

import secrets
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.chat_sessions.repository import SessionRepository
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from k8s_incident_agent.telegram_chat.repository import TelegramChatRepository
from k8s_incident_agent.telegram_chat.schemas import (
    CallbackKind,
    TelegramInboundUpdate,
    classify_callback,
    parse_incident_quick,
)

telegram_chat_router = APIRouter(prefix="/api/v1/telegram", tags=["telegram-chat"])


async def get_db(request: Request) -> AsyncDatabase:
    if get_mongo_database in request.app.dependency_overrides:
        override = request.app.dependency_overrides[get_mongo_database]
        result = override()
        if hasattr(result, "__await__"):
            return await result
        return result
    if getattr(request.app.state, "mongo_db", None) is not None:
        return request.app.state.mongo_db
    return get_mongo_database()


def _normalize_inbound_update(payload: dict[str, Any]) -> TelegramInboundUpdate | None:
    update_id = payload.get("update_id")
    if not isinstance(update_id, int) or update_id < 0:
        return None

    # 1. Standard text message or reply
    message = payload.get("message")
    if isinstance(message, dict):
        sender = message.get("from")
        chat = message.get("chat")
        text = message.get("text")
        if not isinstance(sender, dict) or not isinstance(chat, dict) or not isinstance(text, str):
            return None
        if sender.get("is_bot") is True:
            return None

        reply_to_message = message.get("reply_to_message")
        reply_to_id = (
            reply_to_message.get("message_id")
            if isinstance(reply_to_message, dict) and isinstance(reply_to_message.get("message_id"), int)
            else None
        )

        try:
            return TelegramInboundUpdate(
                update_id=update_id,
                message_id=message.get("message_id"),
                chat_id=chat.get("id"),
                user_id=sender.get("id"),
                username=sender.get("username"),
                text=text,
                reply_to_message_id=reply_to_id,
            )
        except (ValidationError, TypeError, ValueError):
            return None

    # 2. Inline keyboard callback query
    callback_query = payload.get("callback_query")
    if isinstance(callback_query, dict):
        cb_id = callback_query.get("id")
        cb_data = callback_query.get("data")
        sender = callback_query.get("from")
        cb_message = callback_query.get("message")
        if not isinstance(cb_id, str) or not isinstance(cb_data, str) or not isinstance(sender, dict):
            return None
        if sender.get("is_bot") is True:
            return None

        chat_id = None
        message_id = None
        if isinstance(cb_message, dict):
            chat = cb_message.get("chat")
            if isinstance(chat, dict):
                chat_id = chat.get("id")
            message_id = cb_message.get("message_id")

        if chat_id is None:
            return None

        try:
            return TelegramInboundUpdate(
                update_id=update_id,
                message_id=message_id,
                chat_id=chat_id,
                user_id=sender.get("id"),
                username=sender.get("username"),
                callback_query_id=cb_id,
                callback_data=cb_data,
            )
        except (ValidationError, TypeError, ValueError):
            return None

    return None


async def callback_is_acceptable(session: Any, inbound: TelegramInboundUpdate) -> bool:
    """Reject unknown callbacks and discuss buttons for sessions not bound to this chat."""
    if not inbound.callback_data:
        return True
    kind = classify_callback(inbound.callback_data)
    if kind == CallbackKind.UNKNOWN:
        return False
    if kind == CallbackKind.DISCUSS:
        try:
            session_uuid = str(UUID(inbound.callback_data.split(":", 1)[1]))
        except (ValueError, TypeError, IndexError):
            return False
        return await SessionRepository(session).is_session_bound_to_chat(session_uuid, str(inbound.chat_id))
    if kind == CallbackKind.INCIDENT_QUICK:
        parsed = parse_incident_quick(inbound.callback_data)
        return parsed is not None and await SessionRepository(session).is_session_bound_to_chat(
            parsed[1], str(inbound.chat_id)
        )
    return True


@telegram_chat_router.post("/webhook")
async def telegram_webhook(
    payload: dict[str, Any] = Body(...),
    secret_token: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
    db: AsyncDatabase = Depends(get_db),
) -> dict[str, bool]:
    configured_secret = settings.TELEGRAM_WEBHOOK_SECRET
    if not configured_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram webhook is not configured",
        )
    if secret_token is None or not secrets.compare_digest(secret_token, configured_secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    inbound = _normalize_inbound_update(payload)
    if inbound is None:
        return {"ok": True, "accepted": False}

    allowed_chats = settings.telegram_allowed_chat_ids
    allowed_users = settings.telegram_allowed_user_ids
    if (
        not allowed_chats
        or not allowed_users
        or inbound.chat_id not in allowed_chats
        or inbound.user_id not in allowed_users
    ):
        return {"ok": True, "accepted": False}

    if not await callback_is_acceptable(db, inbound):
        return {"ok": True, "accepted": False}

    accepted = await TelegramChatRepository(db).enqueue(inbound)
    return {"ok": True, "accepted": accepted}
