"""Worker for durable Telegram action-card delivery and lifecycle convergence."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any


from k8s_incident_agent.actions.domain import ActionRequest, ActionState
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.notifications.domain import compute_retry_at
from k8s_incident_agent.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.metrics import telegram_action_delivery_seconds
from k8s_incident_agent.telegram_chat.action_presenter import render_action_card
from k8s_incident_agent.telegram_chat.action_repository import (
    TelegramActionCardClaim,
    TelegramActionCardRepository,
)
from k8s_incident_agent.platform_kernel.mongo import commit_unit, open_db

logger = logging.getLogger(__name__)

TERMINAL_STATES = frozenset({
    ActionState.SUCCEEDED,
    ActionState.FAILED,
    ActionState.INCONCLUSIVE,
    ActionState.REJECTED,
    ActionState.EXPIRED,
    ActionState.CANCELLED,
    ActionState.POLICY_DENIED,
})


from contextlib import asynccontextmanager
from pymongo.asynchronous.database import AsyncDatabase


class TelegramActionCardWorker:
    """Durable worker that claims due action cards and converges them to ACP state."""

    def __init__(
        self,
        session_factory: Any,
        telegram_client: TelegramClient,
        worker_id: str | None = None,
        lease_seconds: int = 60,
        poll_interval: float = 1.0,
        max_attempts: int = 5,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.telegram_client = telegram_client
        self.worker_id = worker_id or f"card-worker-{uuid.uuid4().hex[:8]}"
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval
        self.max_attempts = max_attempts
        self.now = now_fn or (lambda: datetime.now(timezone.utc))
        self._running = False

    @asynccontextmanager
    async def _get_session(self):
        if isinstance(self.session_factory, AsyncDatabase):
            yield self.session_factory
        elif callable(self.session_factory):
            async with open_db(self.session_factory) as session:
                yield session
        else:
            yield self.session_factory

    async def run_once(self) -> bool:
        """Process a single due action card without holding DB locks during HTTP I/O."""
        now = self.now()

        # Step 1: Claim due card in a short DB transaction
        claim: TelegramActionCardClaim | None = None
        request: ActionRequest | None = None
        view: Any = None

        async with self._get_session() as session:
            card_repo = TelegramActionCardRepository(session)
            claim = await card_repo.claim_due_card(
                worker_id=self.worker_id,
                lease_seconds=self.lease_seconds,
                now=now,
            )
            if claim is None:
                return False

            card = await card_repo.get_by_id(claim.card_id)
            if card is None:
                return False

            action_repo = ActionRepository(session)
            request = await action_repo.get(claim.action_request_id)
            if request is None:
                await card_repo.mark_failed(
                    claim.card_id,
                    claim.claim_token,
                    error_code="ACTION_NOT_FOUND",
                    error_message=f"Action request {claim.action_request_id} not found",
                    now=now,
                )
                await commit_unit(session)
                return True

            callbacks = await card_repo.ensure_callbacks_for_state(card, request, now=now)
            await commit_unit(session)
            view = render_action_card(request, callbacks, now=now)

        # Step 2: Deliver message via Telegram HTTP I/O (no DB transaction held)
        operation = "send" if claim.message_id is None else "edit"
        start_time = time.time()
        receipt: TelegramDeliveryReceipt

        try:
            if claim.message_id is None:
                receipt = await self.telegram_client.send_message(
                    chat_id=str(claim.chat_id),
                    text=view.text,
                    reply_markup=view.reply_markup,
                    reply_to_message_id=str(claim.reply_to_message_id)
                    if claim.reply_to_message_id
                    else None,
                    parse_mode="HTML",
                )
            else:
                receipt = await self.telegram_client.edit_message(
                    chat_id=str(claim.chat_id),
                    message_id=str(claim.message_id),
                    text=view.text,
                    reply_markup=view.reply_markup,
                    parse_mode="HTML",
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Unexpected error during Telegram card delivery: %s", exc)
            receipt = TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                error=f"Unexpected error: {exc}",
            )

        duration = time.time() - start_time
        try:
            telegram_action_delivery_seconds.labels(
                operation=operation,
                result=receipt.status.lower(),
            ).observe(duration)
        except Exception:  # noqa: BLE001, S110
            pass

        # Step 3: Persist receipt in a new short DB transaction with fencing
        await self._persist_receipt(claim, request, receipt, now=self.now())
        return True

    async def _persist_receipt(
        self,
        claim: TelegramActionCardClaim,
        request: ActionRequest,
        receipt: TelegramDeliveryReceipt,
        *,
        now: datetime,
    ) -> None:
        async with self._get_session() as session:
            card_repo = TelegramActionCardRepository(session)

            if receipt.status == "SENT":
                msg_id = int(receipt.message_id) if receipt.message_id else (claim.message_id or 0)
                await card_repo.mark_delivered(
                    claim.card_id,
                    claim.claim_token,
                    message_id=msg_id,
                    rendered_lock_version=request.lock_version,
                    rendered_state=request.state.value,
                    now=now,
                )
                await commit_unit(session)
                return

            if receipt.status == "RETRYING":
                if claim.attempt_count >= self.max_attempts:
                    await card_repo.mark_failed(
                        claim.card_id,
                        claim.claim_token,
                        error_code="MAX_ATTEMPTS_EXCEEDED",
                        error_message=receipt.error or "Max delivery attempts exceeded",
                        now=now,
                    )
                    await commit_unit(session)
                    return

                if receipt.retry_after is not None:
                    available_at = now + timedelta(seconds=receipt.retry_after)
                    error_code = "RATE_LIMITED"
                else:
                    available_at = compute_retry_at(
                        now,
                        attempt=claim.attempt_count,
                        base=settings.NOTIFICATION_RETRY_BASE_SECONDS,
                        cap=settings.NOTIFICATION_RETRY_CAP_SECONDS,
                        jitter=0.0,
                    )
                    err = (receipt.error or "").lower()
                    error_code = "NETWORK_ERROR" if "network" in err else "TELEGRAM_RETRY"

                await card_repo.mark_retrying(
                    claim.card_id,
                    claim.claim_token,
                    available_at=available_at,
                    error_code=error_code,
                    error_message=receipt.error or "",
                    now=now,
                )
                await commit_unit(session)
                return

            # receipt.status == "FAILED"
            err_lower = (receipt.error or "").lower()
            is_not_found = (
                "message to edit not found" in err_lower or "message not found" in err_lower
            )
            is_terminal = request.state in TERMINAL_STATES

            if is_not_found and not is_terminal and claim.attempt_count < self.max_attempts:
                # Non-terminal card whose message was deleted: clear message_id and schedule replacement
                await card_repo.clear_message_and_reschedule(
                    claim.card_id,
                    claim.claim_token,
                    error_code="MESSAGE_NOT_FOUND",
                    error_message=receipt.error or "Message not found, rescheduling",
                    now=now,
                )
            else:
                # Terminal card or fatal failure or max attempts: mark failed
                await card_repo.mark_failed(
                    claim.card_id,
                    claim.claim_token,
                    error_code="DELIVERY_FAILED",
                    error_message=receipt.error or "Delivery failed",
                    now=now,
                )

            await commit_unit(session)

    async def recover_stale_claims(self) -> int:
        """Recover cards whose lease has expired back to PENDING state."""
        async with self._get_session() as session:
            repo = TelegramActionCardRepository(session)
            count = await repo.recover_stale_claims(now=self.now())
            await commit_unit(session)
            return count

    async def run_loop(self) -> None:
        """Main worker polling loop with exception containment."""
        self._running = True
        while self._running:
            try:
                await self.recover_stale_claims()
                handled = await self.run_once()
                if not handled:
                    await asyncio.sleep(self.poll_interval)
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Error in TelegramActionCardWorker loop")
                await asyncio.sleep(self.poll_interval)

    def stop(self) -> None:
        """Signal the worker loop to terminate."""
        self._running = False
