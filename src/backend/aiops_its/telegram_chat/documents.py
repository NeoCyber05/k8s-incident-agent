"""MongoDB document serializers and factories for Telegram chat operations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ==============================================================================
# TELEGRAM CHAT UPDATES
# ==============================================================================

def telegram_update_to_document(update: Any) -> dict[str, Any]:
    """Convert a Telegram update record/model into a MongoDB document."""
    return {
        "_id": int(update.update_id),
        "message_id": int(update.message_id) if update.message_id is not None else None,
        "chat_id": int(update.chat_id),
        "user_id": int(update.user_id),
        "username": update.username,
        "text": update.text,
        "state": getattr(update.state, "value", str(update.state)),
        "attempts": int(update.attempts),
        "available_at": _ensure_utc(update.available_at),
        "claimed_at": _ensure_utc(update.claimed_at),
        "completed_at": _ensure_utc(update.completed_at),
        "run_id": update.run_id,
        "last_error_code": update.last_error_code,
        "reply_to_message_id": int(update.reply_to_message_id) if update.reply_to_message_id is not None else None,
        "callback_query_id": update.callback_query_id,
        "callback_data": update.callback_data,
        "session_id": update.session_id,
        "created_at": _ensure_utc(update.created_at),
    }


def telegram_update_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    """Return dictionary representation of telegram update document."""
    return {
        "update_id": int(doc["_id"]),
        "message_id": int(doc["message_id"]) if doc.get("message_id") is not None else None,
        "chat_id": int(doc["chat_id"]),
        "user_id": int(doc["user_id"]),
        "username": doc.get("username"),
        "text": doc.get("text"),
        "state": doc.get("state"),
        "attempts": int(doc.get("attempts", 0)),
        "available_at": _ensure_utc(doc.get("available_at")),
        "claimed_at": _ensure_utc(doc.get("claimed_at")),
        "completed_at": _ensure_utc(doc.get("completed_at")),
        "run_id": doc.get("run_id"),
        "last_error_code": doc.get("last_error_code"),
        "reply_to_message_id": int(doc["reply_to_message_id"]) if doc.get("reply_to_message_id") is not None else None,
        "callback_query_id": doc.get("callback_query_id"),
        "callback_data": doc.get("callback_data"),
        "session_id": doc.get("session_id"),
        "created_at": _ensure_utc(doc.get("created_at")),
    }


# ==============================================================================
# TELEGRAM CHAT MESSAGES
# ==============================================================================

def telegram_message_to_document(msg: Any) -> dict[str, Any]:
    return {
        "_id": str(getattr(msg, "id", None) or uuid.uuid4()),
        "chat_id": int(msg.chat_id),
        "user_id": int(msg.user_id),
        "role": str(msg.role),
        "content": str(msg.content),
        "source_update_id": int(msg.source_update_id) if getattr(msg, "source_update_id", None) is not None else None,
        "run_id": getattr(msg, "run_id", None),
        "session_id": getattr(msg, "session_id", None),
        "created_at": _ensure_utc(getattr(msg, "created_at", None) or datetime.now(timezone.utc)),
    }


def telegram_message_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc["_id"]),
        "chat_id": int(doc["chat_id"]),
        "user_id": int(doc["user_id"]),
        "role": str(doc["role"]),
        "content": str(doc["content"]),
        "source_update_id": int(doc["source_update_id"]) if doc.get("source_update_id") is not None else None,
        "run_id": doc.get("run_id"),
        "session_id": doc.get("session_id"),
        "created_at": _ensure_utc(doc.get("created_at")),
    }


# ==============================================================================
# TELEGRAM TOOL MESSAGES
# ==============================================================================

def telegram_tool_message_to_document(tm: Any) -> dict[str, Any]:
    return {
        "_id": str(getattr(tm, "id", None) or uuid.uuid4()),
        "update_id": int(tm.update_id),
        "tool_call_id": str(tm.tool_call_id),
        "telegram_message_id": str(tm.telegram_message_id),
        "created_at": _ensure_utc(getattr(tm, "created_at", None) or datetime.now(timezone.utc)),
    }


def telegram_tool_message_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc["_id"]),
        "update_id": int(doc["update_id"]),
        "tool_call_id": str(doc["tool_call_id"]),
        "telegram_message_id": str(doc["telegram_message_id"]),
        "created_at": _ensure_utc(doc.get("created_at")),
    }


# ==============================================================================
# TELEGRAM CHAT TARGETS
# ==============================================================================

def telegram_chat_target_to_document(ct: Any) -> dict[str, Any]:
    return {
        "_id": f"{int(ct.chat_id)}:{int(ct.user_id)}",
        "chat_id": int(ct.chat_id),
        "user_id": int(ct.user_id),
        "target_id": str(ct.target_id),
        "adhoc_session_id": getattr(ct, "adhoc_session_id", None),
        "updated_at": _ensure_utc(getattr(ct, "updated_at", None) or datetime.now(timezone.utc)),
    }


def telegram_chat_target_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "chat_id": int(doc["chat_id"]),
        "user_id": int(doc["user_id"]),
        "target_id": str(doc["target_id"]),
        "adhoc_session_id": doc.get("adhoc_session_id"),
        "updated_at": _ensure_utc(doc.get("updated_at")),
    }


# ==============================================================================
# TELEGRAM ACTION CARDS
# ==============================================================================

def telegram_action_card_to_document(card: Any) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(getattr(card, "id", None) or uuid.uuid4()),
        "action_request_id": str(card.action_request_id),
        "session_id": getattr(card, "session_id", None),
        "chat_id": int(card.chat_id),
        "message_id": int(card.message_id) if getattr(card, "message_id", None) is not None else None,
        "reply_to_message_id": int(card.reply_to_message_id) if getattr(card, "reply_to_message_id", None) is not None else None,
        "desired_action_lock_version": int(card.desired_action_lock_version),
        "rendered_action_lock_version": int(getattr(card, "rendered_action_lock_version", -1)),
        "rendered_state": getattr(card, "rendered_state", None),
        "delivery_state": str(getattr(card, "delivery_state", "PENDING")),
        "available_at": _ensure_utc(getattr(card, "available_at", None) or now),
        "claimed_at": _ensure_utc(getattr(card, "claimed_at", None)),
        "lease_expires_at": _ensure_utc(getattr(card, "lease_expires_at", None)),
        "claim_token": getattr(card, "claim_token", None),
        "claimed_by": getattr(card, "claimed_by", None),
        "attempt_count": int(getattr(card, "attempt_count", 0)),
        "last_error_code": getattr(card, "last_error_code", None),
        "last_error_message": getattr(card, "last_error_message", None),
        "created_at": _ensure_utc(getattr(card, "created_at", None) or now),
        "updated_at": _ensure_utc(getattr(card, "updated_at", None) or now),
    }


def telegram_action_card_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc["_id"]),
        "action_request_id": str(doc["action_request_id"]),
        "session_id": doc.get("session_id"),
        "chat_id": int(doc["chat_id"]),
        "message_id": int(doc["message_id"]) if doc.get("message_id") is not None else None,
        "reply_to_message_id": int(doc["reply_to_message_id"]) if doc.get("reply_to_message_id") is not None else None,
        "desired_action_lock_version": int(doc.get("desired_action_lock_version", 1)),
        "rendered_action_lock_version": int(doc.get("rendered_action_lock_version", -1)),
        "rendered_state": doc.get("rendered_state"),
        "delivery_state": str(doc.get("delivery_state", "PENDING")),
        "available_at": _ensure_utc(doc.get("available_at")),
        "claimed_at": _ensure_utc(doc.get("claimed_at")),
        "lease_expires_at": _ensure_utc(doc.get("lease_expires_at")),
        "claim_token": doc.get("claim_token"),
        "claimed_by": doc.get("claimed_by"),
        "attempt_count": int(doc.get("attempt_count", 0)),
        "last_error_code": doc.get("last_error_code"),
        "last_error_message": doc.get("last_error_message"),
        "created_at": _ensure_utc(doc.get("created_at")),
        "updated_at": _ensure_utc(doc.get("updated_at")),
    }


# ==============================================================================
# TELEGRAM ACTION CALLBACKS
# ==============================================================================

def telegram_action_callback_to_document(cb: Any) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(cb.id),
        "card_id": str(cb.card_id),
        "intent": getattr(cb.intent, "value", str(cb.intent)),
        "bound_user_id": int(cb.bound_user_id) if getattr(cb, "bound_user_id", None) is not None else None,
        "reason_code": getattr(cb, "reason_code", None),
        "prompt_message_id": int(cb.prompt_message_id) if getattr(cb, "prompt_message_id", None) is not None else None,
        "expires_at": _ensure_utc(cb.expires_at),
        "consumed_at": _ensure_utc(getattr(cb, "consumed_at", None)),
        "action_fingerprint_snapshot": str(cb.action_fingerprint_snapshot),
        "card_message_id_snapshot": int(cb.card_message_id_snapshot) if getattr(cb, "card_message_id_snapshot", None) is not None else None,
        "created_at": _ensure_utc(getattr(cb, "created_at", None) or now),
    }


def telegram_action_callback_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc["_id"]),
        "card_id": str(doc["card_id"]),
        "intent": str(doc["intent"]),
        "bound_user_id": int(doc["bound_user_id"]) if doc.get("bound_user_id") is not None else None,
        "reason_code": doc.get("reason_code"),
        "prompt_message_id": int(doc["prompt_message_id"]) if doc.get("prompt_message_id") is not None else None,
        "expires_at": _ensure_utc(doc.get("expires_at")),
        "consumed_at": _ensure_utc(doc.get("consumed_at")),
        "action_fingerprint_snapshot": str(doc["action_fingerprint_snapshot"]),
        "card_message_id_snapshot": int(doc["card_message_id_snapshot"]) if doc.get("card_message_id_snapshot") is not None else None,
        "created_at": _ensure_utc(doc.get("created_at")),
    }
