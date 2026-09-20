"""Repository for Telegram action cards, claims, and callbacks."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.actions.domain import ActionRequest, ActionState
from aiops_its.telegram_chat.action_models import (
    CallbackIntent,
    TelegramActionCallbackModel,
    TelegramActionCardModel,
)
from aiops_its.telegram_chat.action_presenter import ActionCardCallbacks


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


@dataclass(frozen=True)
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


class TelegramActionCardRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _is_sqlite(self) -> bool:
        bind = self.session.bind
        if bind is None:
            bind = self.session.get_bind()
        return getattr(bind.dialect, "name", "") == "sqlite"

    async def get_by_id(self, card_id: str) -> TelegramActionCardModel | None:
        return await self.session.get(TelegramActionCardModel, card_id)

    async def require_card(self, card_id: str) -> TelegramActionCardModel:
        card = await self.get_by_id(card_id)
        if card is None:
            raise ActionCardError(f"Action card {card_id} not found")
        return card

    async def find_pending_reason_reply(
        self, chat_id: int, user_id: int, reply_to_message_id: int
    ) -> tuple[TelegramActionCallbackModel, TelegramActionCardModel] | None:
        stmt = (
            select(TelegramActionCallbackModel, TelegramActionCardModel)
            .join(TelegramActionCardModel, TelegramActionCallbackModel.card_id == TelegramActionCardModel.id)
            .where(
                TelegramActionCardModel.chat_id == chat_id,
                TelegramActionCallbackModel.bound_user_id == user_id,
                TelegramActionCallbackModel.prompt_message_id == reply_to_message_id,
                TelegramActionCallbackModel.intent == CallbackIntent.REJECT_REASON.value,
                TelegramActionCallbackModel.reason_code == "CUSTOM",
                TelegramActionCallbackModel.consumed_at.is_(None),
            )
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            return None
        return row[0], row[1]

    async def find_unconsumed_confirmation(
        self, card_id: str, user_id: int
    ) -> TelegramActionCallbackModel | None:
        stmt = select(TelegramActionCallbackModel).where(
            TelegramActionCallbackModel.card_id == card_id,
            TelegramActionCallbackModel.intent == CallbackIntent.APPROVE_CONFIRM.value,
            TelegramActionCallbackModel.bound_user_id == user_id,
            TelegramActionCallbackModel.consumed_at.is_(None),
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def set_prompt_message_id(self, callback_id: str, prompt_message_id: int) -> None:
        cb = await self.session.get(TelegramActionCallbackModel, callback_id)
        if cb is not None:
            cb.prompt_message_id = prompt_message_id

    async def get_for_action_chat(self, action_request_id: str, chat_id: int) -> TelegramActionCardModel | None:
        stmt = select(TelegramActionCardModel).where(
            TelegramActionCardModel.action_request_id == action_request_id,
            TelegramActionCardModel.chat_id == chat_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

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
        card = await self.get_for_action_chat(action_request_id, chat_id)
        if card is not None:
            if card.desired_action_lock_version < desired_lock_version:
                card.desired_action_lock_version = desired_lock_version
                card.updated_at = current_time
                if card.delivery_state == "DELIVERED":
                    card.delivery_state = "PENDING"
                    card.available_at = current_time
            if session_id is not None and card.session_id is None:
                card.session_id = session_id
            if reply_to_message_id is not None and card.reply_to_message_id is None:
                card.reply_to_message_id = reply_to_message_id
            return card

        card = TelegramActionCardModel(
            id=str(uuid.uuid4()),
            action_request_id=action_request_id,
            session_id=session_id,
            chat_id=chat_id,
            reply_to_message_id=reply_to_message_id,
            desired_action_lock_version=desired_lock_version,
            rendered_action_lock_version=-1,
            delivery_state="PENDING",
            available_at=current_time,
            created_at=current_time,
            updated_at=current_time,
        )
        self.session.add(card)
        return card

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
        cb = TelegramActionCallbackModel(
            id=token_id,
            card_id=card_id,
            intent=intent_val,
            bound_user_id=bound_user_id,
            reason_code=reason_code,
            prompt_message_id=prompt_message_id,
            expires_at=expires_at,
            action_fingerprint_snapshot=fingerprint,
            card_message_id_snapshot=card_message_id_snapshot,
            created_at=current_time,
        )
        self.session.add(cb)
        return cb

    async def resolve_callback(self, token_id: str) -> TelegramActionCallbackModel:
        cb = await self.session.get(TelegramActionCallbackModel, token_id)
        if cb is None:
            raise CallbackNotFound(f"Callback token {token_id} not found")
        return cb

    async def consume_callback(
        self,
        token_id: str,
        *,
        user_id: int,
        now: datetime | None = None,
        card_message_id: int | None = None,
    ) -> TelegramActionCallbackModel:
        current_time = now or datetime.now(timezone.utc)

        stmt = select(TelegramActionCallbackModel).where(TelegramActionCallbackModel.id == token_id)
        if not self._is_sqlite():
            stmt = stmt.with_for_update()

        cb = (await self.session.execute(stmt)).scalar_one_or_none()
        if cb is None:
            raise CallbackNotFound(f"Callback token {token_id} not found")

        if cb.consumed_at is not None:
            raise CallbackConsumed("Callback token has already been consumed")

        cb_expires_at = (
            cb.expires_at if cb.expires_at.tzinfo else cb.expires_at.replace(tzinfo=timezone.utc)
        )
        current_time_utc = (
            current_time if current_time.tzinfo else current_time.replace(tzinfo=timezone.utc)
        )
        if cb_expires_at <= current_time_utc:
            raise CallbackExpired("Callback token has expired")

        if cb.bound_user_id is not None and cb.bound_user_id != user_id:
            raise CallbackUserMismatch(
                f"Callback bound to user {cb.bound_user_id}, but requested by {user_id}"
            )

        if (
            cb.card_message_id_snapshot is not None
            and card_message_id is not None
            and cb.card_message_id_snapshot != card_message_id
        ):
            raise CallbackMessageMismatch(
                f"Card message snapshot mismatch: expected {cb.card_message_id_snapshot}, got {card_message_id}"
            )

        cb.consumed_at = current_time
        return cb

    async def claim_due_card(
        self,
        *,
        worker_id: str,
        lease_seconds: int,
        now: datetime | None = None,
    ) -> TelegramActionCardClaim | None:
        current_time = now or datetime.now(timezone.utc)

        stmt = (
            select(TelegramActionCardModel)
            .where(
                or_(
                    sa.and_(
                        TelegramActionCardModel.delivery_state.in_(["PENDING", "RETRYING"]),
                        TelegramActionCardModel.available_at <= current_time,
                    ),
                    sa.and_(
                        TelegramActionCardModel.delivery_state == "CLAIMED",
                        TelegramActionCardModel.lease_expires_at <= current_time,
                    ),
                )
            )
            .order_by(
                TelegramActionCardModel.available_at.asc(),
                TelegramActionCardModel.created_at.asc(),
            )
            .limit(1)
        )

        if not self._is_sqlite():
            stmt = stmt.with_for_update(skip_locked=True)

        card = (await self.session.execute(stmt)).scalar_one_or_none()
        if card is None:
            return None

        claim_token = uuid.uuid4().hex
        lease_expires_at = current_time + timedelta(seconds=lease_seconds)

        card.delivery_state = "CLAIMED"
        card.claimed_at = current_time
        card.lease_expires_at = lease_expires_at
        card.claim_token = claim_token
        card.claimed_by = worker_id
        card.attempt_count += 1
        card.updated_at = current_time

        return TelegramActionCardClaim(
            card_id=card.id,
            claim_token=claim_token,
            chat_id=card.chat_id,
            message_id=card.message_id,
            reply_to_message_id=card.reply_to_message_id,
            action_request_id=card.action_request_id,
            desired_action_lock_version=card.desired_action_lock_version,
            rendered_action_lock_version=card.rendered_action_lock_version,
            rendered_state=card.rendered_state,
            attempt_count=card.attempt_count,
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

        card.message_id = message_id
        card.rendered_action_lock_version = rendered_lock_version
        card.rendered_state = rendered_state
        card.claim_token = None
        card.lease_expires_at = None
        card.claimed_by = None
        card.last_error_code = None
        card.last_error_message = None
        card.updated_at = current_time

        if card.desired_action_lock_version > rendered_lock_version:
            card.delivery_state = "PENDING"
            card.available_at = current_time
        else:
            card.delivery_state = "DELIVERED"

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
        card = await self.get_by_id(card_id)
        if card is None or card.claim_token != claim_token:
            return False

        card.delivery_state = "RETRYING"
        card.available_at = available_at
        card.last_error_code = error_code
        card.last_error_message = error_message[:512] if error_message else None
        card.claim_token = None
        card.lease_expires_at = None
        card.claimed_by = None
        card.updated_at = current_time

        return True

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
        card = await self.get_by_id(card_id)
        if card is None or card.claim_token != claim_token:
            return False

        card.delivery_state = "FAILED"
        card.last_error_code = error_code
        card.last_error_message = error_message[:512] if error_message else None
        card.claim_token = None
        card.lease_expires_at = None
        card.claimed_by = None
        card.updated_at = current_time
        return True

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
        card = await self.get_by_id(card_id)
        if card is None or card.claim_token != claim_token:
            return False

        card.message_id = None
        card.delivery_state = "PENDING"
        card.available_at = current_time
        card.last_error_code = error_code
        card.last_error_message = error_message[:512] if error_message else None
        card.claim_token = None
        card.lease_expires_at = None
        card.claimed_by = None
        card.updated_at = current_time
        return True

    async def ensure_callbacks_for_state(
        self,
        card: TelegramActionCardModel,
        request: ActionRequest,
        *,
        now: datetime | None = None,
    ) -> ActionCardCallbacks:
        current_time = now or datetime.now(timezone.utc)
        stmt = select(TelegramActionCallbackModel).where(
            TelegramActionCallbackModel.card_id == card.id,
            TelegramActionCallbackModel.consumed_at.is_(None),
            TelegramActionCallbackModel.expires_at > current_time,
        )
        existing_callbacks = (await self.session.execute(stmt)).scalars().all()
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
        stmt = (
            update(TelegramActionCardModel)
            .where(
                TelegramActionCardModel.delivery_state == "CLAIMED",
                TelegramActionCardModel.lease_expires_at < current_time,
            )
            .values(
                delivery_state="PENDING",
                available_at=current_time,
                claim_token=None,
                lease_expires_at=None,
                claimed_by=None,
                last_error_code="LEASE_EXPIRED",
                updated_at=current_time,
            )
        )
        result = await self.session.execute(stmt)
        return int(result.rowcount)
