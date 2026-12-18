"""Repository for Telegram action cards, claims, and callbacks on MongoDB."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.actions.domain import ActionRequest, ActionState
from k8s_incident_agent.telegram_chat.action_models import (
    CallbackIntent,
    TelegramActionCallbackModel,
    TelegramActionCardModel,
)
from k8s_incident_agent.telegram_chat.action_presenter import ActionCardCallbacks
from k8s_incident_agent.telegram_chat.documents import _ensure_utc


class ActionCardError(Exception):
    """Base error for action card repository operations."""


class CallbackError(ActionCardError):
    """Base error for callback operations."""


class CallbackNotFound(CallbackError):
    """Callback token does not exist."""


class CallbackConsumed(CallbackError):
    """Callback has already been consumed."""


class CallbackExpired(CallbackError):
    """Callback has expired."""


class CallbackUserMismatch(CallbackError):
    """Callback is bound to a different user."""


class CallbackMessageMismatch(CallbackError):
    """Callback card message snapshot does not match the active message."""


@dataclass
class TelegramActionCardClaim:
    card_id: str
    claim_token: str
    chat_id: int
    message_id: int | None
    reply_to_message_id: int | None
    action_request_id: str
    desired_action_lock_version: int
    rendered_action_lock_version: int
    rendered_state: str | None
    attempt_count: int
    lease_expires_at: datetime


def _card_model_from_doc(doc: dict[str, Any]) -> TelegramActionCardModel:
    return TelegramActionCardModel(
        id=str(doc["_id"]),
        action_request_id=str(doc["action_request_id"]),
        session_id=doc.get("session_id"),
        chat_id=int(doc["chat_id"]),
        message_id=int(doc["message_id"]) if doc.get("message_id") is not None else None,
        reply_to_message_id=int(doc["reply_to_message_id"]) if doc.get("reply_to_message_id") is not None else None,
        desired_action_lock_version=int(doc.get("desired_action_lock_version", 1)),
        rendered_action_lock_version=int(doc.get("rendered_action_lock_version", -1)),
        rendered_state=doc.get("rendered_state"),
        delivery_state=str(doc.get("delivery_state", "PENDING")),
        available_at=_ensure_utc(doc.get("available_at")),
        claimed_at=_ensure_utc(doc.get("claimed_at")),
        lease_expires_at=_ensure_utc(doc.get("lease_expires_at")),
        claim_token=doc.get("claim_token"),
        claimed_by=doc.get("claimed_by"),
        attempt_count=int(doc.get("attempt_count", 0)),
        last_error_code=doc.get("last_error_code"),
        last_error_message=doc.get("last_error_message"),
        created_at=_ensure_utc(doc.get("created_at")),
        updated_at=_ensure_utc(doc.get("updated_at")),
    )


def _callback_model_from_doc(doc: dict[str, Any]) -> TelegramActionCallbackModel:
    return TelegramActionCallbackModel(
        id=str(doc["_id"]),
        card_id=str(doc["card_id"]),
        intent=str(doc["intent"]),
        bound_user_id=int(doc["bound_user_id"]) if doc.get("bound_user_id") is not None else None,
        reason_code=doc.get("reason_code"),
        prompt_message_id=int(doc["prompt_message_id"]) if doc.get("prompt_message_id") is not None else None,
        expires_at=_ensure_utc(doc["expires_at"]),
        consumed_at=_ensure_utc(doc.get("consumed_at")),
        action_fingerprint_snapshot=str(doc.get("action_fingerprint_snapshot", "")),
        card_message_id_snapshot=int(doc["card_message_id_snapshot"]) if doc.get("card_message_id_snapshot") is not None else None,
        created_at=_ensure_utc(doc.get("created_at")),
    )


class TelegramActionCardRepository:
    def __init__(self, session: Any) -> None:
        self.session = session
        self._is_mongo = True

    @property
    def cards_col(self) -> Any:
        if hasattr(self.session, "telegram_action_cards"):
            return self.session.telegram_action_cards
        return self.session["telegram_action_cards"]

    @property
    def callbacks_col(self) -> Any:
        if hasattr(self.session, "telegram_action_callbacks"):
            return self.session.telegram_action_callbacks
        return self.session["telegram_action_callbacks"]

    async def get_by_id(self, card_id: str) -> TelegramActionCardModel | None:
        doc = await self.cards_col.find_one({"_id": str(card_id)})
        return _card_model_from_doc(doc) if doc else None

    async def require_card(self, card_id: str) -> TelegramActionCardModel:
        card = await self.get_by_id(card_id)
        if card is None:
            raise ActionCardError(f"Action card {card_id} not found")
        return card

    async def find_pending_reason_reply(
        self, chat_id: int, user_id: int, reply_to_message_id: int
    ) -> tuple[TelegramActionCallbackModel, TelegramActionCardModel] | None:
        cb_doc = await self.callbacks_col.find_one({
            "bound_user_id": int(user_id),
            "prompt_message_id": int(reply_to_message_id),
            "intent": CallbackIntent.REJECT_REASON.value,
            "reason_code": "CUSTOM",
            "consumed_at": None,
        })
        if cb_doc is None:
            return None
        card_doc = await self.cards_col.find_one({
            "_id": cb_doc["card_id"],
            "chat_id": int(chat_id),
        })
        if card_doc is None:
            return None
        return _callback_model_from_doc(cb_doc), _card_model_from_doc(card_doc)

    async def find_unconsumed_confirmation(
        self, card_id: str, user_id: int
    ) -> TelegramActionCallbackModel | None:
        doc = await self.callbacks_col.find_one({
            "card_id": str(card_id),
            "intent": CallbackIntent.APPROVE_CONFIRM.value,
            "bound_user_id": int(user_id),
            "consumed_at": None,
        })
        return _callback_model_from_doc(doc) if doc else None

    async def set_prompt_message_id(self, callback_id: str, prompt_message_id: int) -> None:
        await self.callbacks_col.update_one(
            {"_id": str(callback_id)},
            {"$set": {"prompt_message_id": int(prompt_message_id)}},
        )

    async def get_for_action_chat(self, action_request_id: str, chat_id: int) -> TelegramActionCardModel | None:
        doc = await self.cards_col.find_one({
            "action_request_id": str(action_request_id),
            "chat_id": int(chat_id),
        })
        return _card_model_from_doc(doc) if doc else None

    async def get_or_create_card(
        self,
        *,
        action_request_id: str,
        session_id: str | None,
        chat_id: int,
        reply_to_message_id: int | None,
        desired_lock_version: int,
        now: datetime | None = None,
    ) -> TelegramActionCardModel:
        current_time = now or datetime.now(timezone.utc)
        doc = await self.cards_col.find_one({
            "action_request_id": str(action_request_id),
            "chat_id": int(chat_id),
        })
        if doc is not None:
            update_fields: dict[str, Any] = {}
            if int(doc.get("desired_action_lock_version", 1)) < desired_lock_version:
                update_fields["desired_action_lock_version"] = desired_lock_version
                update_fields["updated_at"] = _ensure_utc(current_time)
                if doc.get("delivery_state") == "DELIVERED":
                    update_fields["delivery_state"] = "PENDING"
                    update_fields["available_at"] = _ensure_utc(current_time)
            if session_id is not None and doc.get("session_id") is None:
                update_fields["session_id"] = session_id
            if reply_to_message_id is not None and doc.get("reply_to_message_id") is None:
                update_fields["reply_to_message_id"] = int(reply_to_message_id)

            if update_fields:
                doc = await self.cards_col.find_one_and_update(
                    {"_id": doc["_id"]},
                    {"$set": update_fields},
                    return_document=ReturnDocument.AFTER,
                )
            return _card_model_from_doc(doc)

        new_card_id = str(uuid.uuid4())
        new_doc = {
            "_id": new_card_id,
            "action_request_id": str(action_request_id),
            "session_id": session_id,
            "chat_id": int(chat_id),
            "reply_to_message_id": int(reply_to_message_id) if reply_to_message_id is not None else None,
            "desired_action_lock_version": int(desired_lock_version),
            "rendered_action_lock_version": -1,
            "delivery_state": "PENDING",
            "available_at": _ensure_utc(current_time),
            "created_at": _ensure_utc(current_time),
            "updated_at": _ensure_utc(current_time),
        }
        await self.cards_col.insert_one(new_doc)
        return _card_model_from_doc(new_doc)

    async def create_callback(
        self,
        card_id: str,
        *,
        intent: CallbackIntent | str,
        bound_user_id: int | None = None,
        reason_code: str | None = None,
        fingerprint: str,
        expires_at: datetime,
        prompt_message_id: int | None = None,
        card_message_id_snapshot: int | None = None,
        now: datetime | None = None,
    ) -> TelegramActionCallbackModel:
        current_time = now or datetime.now(timezone.utc)
        intent_val = intent.value if isinstance(intent, CallbackIntent) else str(intent)
        token_id = secrets.token_urlsafe(16)

        doc = {
            "_id": token_id,
            "card_id": str(card_id),
            "intent": intent_val,
            "bound_user_id": int(bound_user_id) if bound_user_id is not None else None,
            "reason_code": reason_code,
            "prompt_message_id": int(prompt_message_id) if prompt_message_id is not None else None,
            "expires_at": _ensure_utc(expires_at),
            "action_fingerprint_snapshot": fingerprint,
            "card_message_id_snapshot": int(card_message_id_snapshot) if card_message_id_snapshot is not None else None,
            "created_at": _ensure_utc(current_time),
        }
        await self.callbacks_col.insert_one(doc)
        return _callback_model_from_doc(doc)

    async def resolve_callback(self, token_id: str) -> TelegramActionCallbackModel:
        doc = await self.callbacks_col.find_one({"_id": str(token_id)})
        if doc is None:
            raise CallbackNotFound(f"Callback token {token_id} not found")
        return _callback_model_from_doc(doc)

    async def consume_callback(
        self,
        token_id: str,
        *,
        user_id: int,
        now: datetime | None = None,
        card_message_id: int | None = None,
    ) -> TelegramActionCallbackModel:
        current_time = now or datetime.now(timezone.utc)
        doc = await self.callbacks_col.find_one({"_id": str(token_id)})
        if doc is None:
            raise CallbackNotFound(f"Callback token {token_id} not found")

        if doc.get("consumed_at") is not None:
            raise CallbackConsumed("Callback token has already been consumed")

        cb_expires_at = _ensure_utc(doc["expires_at"])
        current_time_utc = _ensure_utc(current_time)
        if cb_expires_at <= current_time_utc:
            raise CallbackExpired("Callback token has expired")

        if doc.get("bound_user_id") is not None and doc["bound_user_id"] != int(user_id):
            raise CallbackUserMismatch(
                f"Callback bound to user {doc['bound_user_id']}, but requested by {user_id}"
            )

        if (
            doc.get("card_message_id_snapshot") is not None
            and card_message_id is not None
            and doc["card_message_id_snapshot"] != int(card_message_id)
        ):
            raise CallbackMessageMismatch(
                f"Card message snapshot mismatch: expected {doc['card_message_id_snapshot']}, got {card_message_id}"
            )

        await self.callbacks_col.update_one(
            {"_id": str(token_id)},
            {"$set": {"consumed_at": current_time_utc}},
        )
        doc["consumed_at"] = current_time_utc
        return _callback_model_from_doc(doc)

    async def claim_due_card(
        self,
        *,
        worker_id: str,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> TelegramActionCardClaim | None:
        current_time = now or datetime.now(timezone.utc)
        query = {
            "$or": [
                {
                    "delivery_state": {"$in": ["PENDING", "RETRYING"]},
                    "available_at": {"$lte": _ensure_utc(current_time)},
                },
                {
                    "delivery_state": "CLAIMED",
                    "lease_expires_at": {"$lte": _ensure_utc(current_time)},
                },
            ]
        }
        claim_token = uuid.uuid4().hex
        lease_expires_at = current_time + timedelta(seconds=lease_seconds)

        doc = await self.cards_col.find_one_and_update(
            query,
            {
                "$set": {
                    "delivery_state": "CLAIMED",
                    "claimed_at": _ensure_utc(current_time),
                    "lease_expires_at": _ensure_utc(lease_expires_at),
                    "claim_token": claim_token,
                    "claimed_by": worker_id,
                    "updated_at": _ensure_utc(current_time),
                },
                "$inc": {"attempt_count": 1},
            },
            sort=[("available_at", 1), ("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None

        return TelegramActionCardClaim(
            card_id=doc["_id"],
            claim_token=claim_token,
            chat_id=doc["chat_id"],
            message_id=doc.get("message_id"),
            reply_to_message_id=doc.get("reply_to_message_id"),
            action_request_id=doc["action_request_id"],
            desired_action_lock_version=doc.get("desired_action_lock_version", 1),
            rendered_action_lock_version=doc.get("rendered_action_lock_version", -1),
            rendered_state=doc.get("rendered_state"),
            attempt_count=doc.get("attempt_count", 0),
            lease_expires_at=lease_expires_at,
        )

    async def mark_delivered(
        self,
        card_id: str,
        claim_token: str,
        *,
        message_id: int,
        rendered_lock_version: int,
        rendered_state: str,
        now: datetime | None = None,
    ) -> bool:
        current_time = now or datetime.now(timezone.utc)
        card = await self.get_by_id(card_id)
        if card is None or card.claim_token != claim_token:
            return False

        new_delivery_state = "PENDING" if card.desired_action_lock_version > rendered_lock_version else "DELIVERED"
        await self.cards_col.update_one(
            {"_id": str(card_id), "claim_token": str(claim_token)},
            {
                "$set": {
                    "message_id": int(message_id),
                    "rendered_action_lock_version": int(rendered_lock_version),
                    "rendered_state": str(rendered_state),
                    "delivery_state": new_delivery_state,
                    "available_at": _ensure_utc(current_time) if new_delivery_state == "PENDING" else card.available_at,
                    "claim_token": None,
                    "lease_expires_at": None,
                    "claimed_by": None,
                    "last_error_code": None,
                    "last_error_message": None,
                    "updated_at": _ensure_utc(current_time),
                }
            },
        )
        return True

    async def mark_retrying(
        self,
        card_id: str,
        claim_token: str,
        *,
        available_at: datetime,
        error_code: str,
        error_message: str,
        now: datetime | None = None,
    ) -> bool:
        current_time = now or datetime.now(timezone.utc)
        res = await self.cards_col.update_one(
            {"_id": str(card_id), "claim_token": str(claim_token)},
            {
                "$set": {
                    "delivery_state": "RETRYING",
                    "available_at": _ensure_utc(available_at),
                    "last_error_code": str(error_code),
                    "last_error_message": str(error_message[:512]) if error_message else None,
                    "claim_token": None,
                    "lease_expires_at": None,
                    "claimed_by": None,
                    "updated_at": _ensure_utc(current_time),
                }
            },
        )
        return res.modified_count > 0

    async def mark_failed(
        self,
        card_id: str,
        claim_token: str,
        *,
        error_code: str,
        error_message: str,
        now: datetime | None = None,
    ) -> bool:
        current_time = now or datetime.now(timezone.utc)
        res = await self.cards_col.update_one(
            {"_id": str(card_id), "claim_token": str(claim_token)},
            {
                "$set": {
                    "delivery_state": "FAILED",
                    "last_error_code": str(error_code),
                    "last_error_message": str(error_message[:512]) if error_message else None,
                    "claim_token": None,
                    "lease_expires_at": None,
                    "claimed_by": None,
                    "updated_at": _ensure_utc(current_time),
                }
            },
        )
        return res.modified_count > 0

    async def clear_message_and_reschedule(
        self,
        card_id: str,
        claim_token: str,
        *,
        error_code: str = "MESSAGE_NOT_FOUND",
        error_message: str = "Message not found, rescheduling new message",
        now: datetime | None = None,
    ) -> bool:
        current_time = now or datetime.now(timezone.utc)
        res = await self.cards_col.update_one(
            {"_id": str(card_id), "claim_token": str(claim_token)},
            {
                "$set": {
                    "message_id": None,
                    "delivery_state": "PENDING",
                    "available_at": _ensure_utc(current_time),
                    "last_error_code": str(error_code),
                    "last_error_message": str(error_message[:512]) if error_message else None,
                    "claim_token": None,
                    "lease_expires_at": None,
                    "claimed_by": None,
                    "updated_at": _ensure_utc(current_time),
                }
            },
        )
        return res.modified_count > 0

    async def ensure_callbacks_for_state(
        self,
        card: TelegramActionCardModel,
        request: ActionRequest,
        *,
        now: datetime | None = None,
    ) -> ActionCardCallbacks:
        current_time = now or datetime.now(timezone.utc)
        cursor = self.callbacks_col.find({
            "card_id": str(card.id),
            "consumed_at": None,
            "expires_at": {"$gt": _ensure_utc(current_time)},
        })
        existing_callbacks = [_callback_model_from_doc(d) async for d in cursor]
        by_intent = {cb.intent: cb for cb in existing_callbacks}

        detail_cb = by_intent.get(CallbackIntent.VIEW_DETAIL.value)
        approve_cb = by_intent.get(CallbackIntent.APPROVE_BEGIN.value)
        reject_cb = by_intent.get(CallbackIntent.REJECT_BEGIN.value)

        expires_at = request.expires_at or (current_time + timedelta(hours=24))

        if request.state == ActionState.AWAITING_APPROVAL:
            if detail_cb is None:
                detail_cb = await self.create_callback(
                    card.id,
                    intent=CallbackIntent.VIEW_DETAIL,
                    fingerprint=request.fingerprint,
                    expires_at=expires_at,
                    card_message_id_snapshot=card.message_id,
                    now=current_time,
                )
            if approve_cb is None:
                approve_cb = await self.create_callback(
                    card.id,
                    intent=CallbackIntent.APPROVE_BEGIN,
                    fingerprint=request.fingerprint,
                    expires_at=expires_at,
                    card_message_id_snapshot=card.message_id,
                    now=current_time,
                )
            if reject_cb is None:
                reject_cb = await self.create_callback(
                    card.id,
                    intent=CallbackIntent.REJECT_BEGIN,
                    fingerprint=request.fingerprint,
                    expires_at=expires_at,
                    card_message_id_snapshot=card.message_id,
                    now=current_time,
                )
            return ActionCardCallbacks(
                detail=f"ac:{detail_cb.id}",
                approve_begin=f"ac:{approve_cb.id}",
                reject_begin=f"ac:{reject_cb.id}",
            )

        if request.state in (ActionState.APPROVED, ActionState.EXECUTING, ActionState.VERIFYING):
            if detail_cb is None:
                detail_cb = await self.create_callback(
                    card.id,
                    intent=CallbackIntent.VIEW_DETAIL,
                    fingerprint=request.fingerprint,
                    expires_at=expires_at,
                    card_message_id_snapshot=card.message_id,
                    now=current_time,
                )
            return ActionCardCallbacks(
                detail=f"ac:{detail_cb.id}",
            )

        return ActionCardCallbacks()

    async def recover_stale_claims(self, now: datetime | None = None) -> int:
        current_time = now or datetime.now(timezone.utc)
        res = await self.cards_col.update_many(
            {
                "delivery_state": "CLAIMED",
                "lease_expires_at": {"$lt": _ensure_utc(current_time)},
            },
            {
                "$set": {
                    "delivery_state": "PENDING",
                    "available_at": _ensure_utc(current_time),
                    "claim_token": None,
                    "lease_expires_at": None,
                    "claimed_by": None,
                    "last_error_code": "LEASE_EXPIRED",
                    "updated_at": _ensure_utc(current_time),
                }
            },
        )
        return int(res.modified_count)
