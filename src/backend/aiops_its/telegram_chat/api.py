"""Authenticated HTTPS ingress for Telegram Bot API updates."""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import TelegramInboundMessage

telegram_chat_router = APIRouter(prefix="/api/v1/telegram", tags=["telegram-chat"])


def _normalize_text_update(payload: dict[str, Any]) -> TelegramInboundMessage | None:
    message = payload.get("message")
    if not isinstance(message, dict):
        return None
    sender = message.get("from")
    chat = message.get("chat")
    text = message.get("text")
    if not isinstance(sender, dict) or not isinstance(chat, dict) or not isinstance(text, str):
        return None
    if sender.get("is_bot") is True:
        return None
    try:
        return TelegramInboundMessage(
            update_id=payload.get("update_id"),
            message_id=message.get("message_id"),
            chat_id=chat.get("id"),
            user_id=sender.get("id"),
            username=sender.get("username"),
            text=text,
        )
    except (ValidationError, TypeError, ValueError):
        return None


@telegram_chat_router.post("/webhook")
async def telegram_webhook(
    payload: dict[str, Any] = Body(...),
    secret_token: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, bool]:
    configured_secret = settings.TELEGRAM_WEBHOOK_SECRET
    if not configured_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram webhook is not configured",
        )
    if secret_token is None or not secrets.compare_digest(secret_token, configured_secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    message = _normalize_text_update(payload)
    if message is None:
        return {"ok": True, "accepted": False}

    allowed_chats = settings.telegram_allowed_chat_ids
    allowed_users = settings.telegram_allowed_user_ids
    if (
        not allowed_chats
        or not allowed_users
        or message.chat_id not in allowed_chats
        or message.user_id not in allowed_users
    ):
        return {"ok": True, "accepted": False}

    accepted = await TelegramChatRepository(session).enqueue(message)
    return {"ok": True, "accepted": accepted}
