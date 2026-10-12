"""Integration bridge between the Action Control Plane and Telegram action cards on MongoDB."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.actions.domain import ActionRequest, ActionState
from aiops_its.actions.repository import ActionRepository
from aiops_its.actions.service import ActionService
from aiops_its.chat_sessions.domain import BindingKind
from aiops_its.platform_kernel.config import settings
from aiops_its.telegram_chat.action_repository import TelegramActionCardRepository


class TelegramActionTransitionRecorder:
    """Records action transitions by atomically scheduling or updating Telegram action cards."""

    def __init__(
        self,
        *,
        allowed_chat_ids: frozenset[int] | None = None,
        now_fn: Any | None = None,
    ) -> None:
        self._allowed_chat_ids = allowed_chat_ids
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    @property
    def allowed_chat_ids(self) -> frozenset[int]:
        if self._allowed_chat_ids is not None:
            return self._allowed_chat_ids
        return settings.telegram_allowed_chat_ids

    async def record(self, session: Any, request: ActionRequest) -> None:
        now = self._now_fn()
        card_repo = TelegramActionCardRepository(session)

        if hasattr(session, "__getitem__"):
            cursor = session["telegram_action_cards"].find({"action_request_id": request.id})
            existing_cards = [doc async for doc in cursor]
            for card in existing_cards:
                desired = card.get("desired_action_lock_version", 0)
                if desired < request.lock_version:
                    update_fields: dict[str, Any] = {
                        "desired_action_lock_version": request.lock_version,
                        "updated_at": now,
                    }
                    if card.get("delivery_state") == "DELIVERED":
                        update_fields["delivery_state"] = "PENDING"
                        update_fields["available_at"] = now
                    await session["telegram_action_cards"].update_one(
                        {"_id": card["_id"]}, {"$set": update_fields}
                    )

            if request.state == ActionState.AWAITING_APPROVAL:
                resolved_targets = await self._resolve_target_chats(session, request.source_correlation_ids)
                for chat_id, reply_to_msg_id, session_id in resolved_targets:
                    if chat_id not in self.allowed_chat_ids:
                        continue
                    await card_repo.get_or_create_card(
                        action_request_id=request.id,
                        session_id=session_id,
                        chat_id=chat_id,
                        reply_to_message_id=reply_to_msg_id,
                        desired_lock_version=request.lock_version,
                        now=now,
                    )

    async def _resolve_target_chats(
        self, session: Any, correlations: Mapping[str, str] | None
    ) -> list[tuple[int, int | None, str | None]]:
        """Resolve (chat_id, reply_to_message_id, session_id) following route precedence.

        Route precedence:
        1. Ad-hoc session via telegram_chat_target.adhoc_session_id
        2. Incident session via chat_channel_binding
        3. No durable correlation -> empty list (no automatic broadcast)
        """
        if not correlations:
            return []

        session_id = correlations.get("session_id")
        incident_id = correlations.get("incident_id")

        if hasattr(session, "__getitem__"):
            # Precedence 1: Ad-hoc session via telegram_chat_targets
            if session_id:
                cursor = session["telegram_chat_targets"].find({"adhoc_session_id": session_id})
                targets = [doc async for doc in cursor]
                if targets:
                    return [(t["chat_id"], None, session_id) for t in targets]

            # Precedence 2: Incident session via chat_channel_bindings
            binding_session_ids: list[str] = []
            if session_id:
                binding_session_ids.append(session_id)

            if incident_id:
                cursor = session["chat_sessions"].find({"incident_id": incident_id}, projection={"_id": 1})
                async for doc in cursor:
                    s_id = doc["_id"]
                    if s_id not in binding_session_ids:
                        binding_session_ids.append(s_id)
            elif session_id:
                chat_session = await session["chat_sessions"].find_one({"_id": session_id})
                if chat_session and chat_session.get("incident_id"):
                    cursor = session["chat_sessions"].find(
                        {"incident_id": chat_session["incident_id"]}, projection={"_id": 1}
                    )
                    async for doc in cursor:
                        s_id = doc["_id"]
                        if s_id not in binding_session_ids:
                            binding_session_ids.append(s_id)

            if binding_session_ids:
                cursor = session["chat_channel_bindings"].find({
                    "session_id": {"$in": binding_session_ids},
                    "channel": "TELEGRAM",
                })
                chat_map: dict[int, tuple[int | None, str | None]] = {}
                async for b in cursor:
                    try:
                        c_id = int(b.get("external_chat_id"))
                    except (ValueError, TypeError):
                        continue

                    msg_id = None
                    try:
                        msg_id = int(b.get("external_message_id"))
                    except (ValueError, TypeError):
                        pass

                    b_kind = b.get("binding_kind")
                    is_anchor_kind = b_kind in {
                        BindingKind.ALERT_NOTIFICATION.value,
                        BindingKind.DISCUSSION_PROMPT.value,
                        "ALERT_NOTIFICATION",
                        "DISCUSSION_PROMPT",
                    }
                    if c_id not in chat_map or (is_anchor_kind and msg_id is not None):
                        chat_map[c_id] = (msg_id, b.get("session_id"))

                return [(c_id, anchor, s_id) for c_id, (anchor, s_id) in chat_map.items()]

        return []


def build_runtime_action_service(session: Any) -> ActionService:
    """Build an ActionService wired with TelegramActionTransitionRecorder."""
    recorder = TelegramActionTransitionRecorder()
    repository = ActionRepository(session, transition_recorder=recorder)
    return ActionService(session, repository=repository)
