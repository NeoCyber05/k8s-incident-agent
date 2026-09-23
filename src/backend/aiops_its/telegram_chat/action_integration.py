"""Integration bridge between the Action Control Plane and Telegram action cards."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.actions.domain import ActionRequest, ActionState
from aiops_its.actions.repository import ActionRepository
from aiops_its.actions.service import ActionService
from aiops_its.chat_sessions.domain import BindingKind
from aiops_its.chat_sessions.persistence import ChatChannelBindingModel, ChatSessionModel
from aiops_its.platform_kernel.config import settings
from aiops_its.telegram_chat.action_models import TelegramActionCardModel
from aiops_its.telegram_chat.action_repository import TelegramActionCardRepository
from aiops_its.telegram_chat.persistence import TelegramChatTargetModel


class TelegramActionTransitionRecorder:
    """Records action transitions by atomically scheduling or updating Telegram action cards."""

    def __init__(self, *, allowed_chat_ids: frozenset[int] | None = None) -> None:
        self._allowed_chat_ids = allowed_chat_ids

    @property
    def allowed_chat_ids(self) -> frozenset[int]:
        if self._allowed_chat_ids is not None:
            return self._allowed_chat_ids
        return settings.telegram_allowed_chat_ids

    async def record(self, session: AsyncSession, request: ActionRequest) -> None:
        now = datetime.now(timezone.utc)
        card_repo = TelegramActionCardRepository(session)

        # 1. Find existing cards for the action and advance desired_action_lock_version
        stmt = select(TelegramActionCardModel).where(
            TelegramActionCardModel.action_request_id == request.id
        )
        existing_cards = (await session.scalars(stmt)).all()

        for card in existing_cards:
            if card.desired_action_lock_version < request.lock_version:
                card.desired_action_lock_version = request.lock_version
                card.updated_at = now
                if card.delivery_state == "DELIVERED":
                    card.delivery_state = "PENDING"
                    card.available_at = now

        # 2. For awaiting approval requests (new or replay repair), resolve chats from durable correlations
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
        self, session: AsyncSession, correlations: Mapping[str, str] | None
    ) -> list[tuple[int, int | None, str | None]]:
        """Resolve (chat_id, reply_to_message_id, session_id) following route precedence.

        Route precedence:
        1. Ad-hoc session via telegram_chat_target.adhoc_session_id
        2. Incident session via chat_channel_binding
        3. No durable correlation -> empty list (no automatic broadcast)

        Raw alert fingerprints are never used to broadcast or create cards.
        """
        if not correlations:
            return []

        session_id = correlations.get("session_id")
        incident_id = correlations.get("incident_id")

        # Precedence 1: Ad-hoc session via telegram_chat_target.adhoc_session_id
        if session_id:
            target_stmt = select(TelegramChatTargetModel).where(
                TelegramChatTargetModel.adhoc_session_id == session_id
            )
            targets = (await session.scalars(target_stmt)).all()
            if targets:
                return [(t.chat_id, None, session_id) for t in targets]

        # Precedence 2: Incident session via chat_channel_binding
        # Check either session_id or incident_id
        binding_session_ids: list[str] = []
        if session_id:
            binding_session_ids.append(session_id)

        if incident_id:
            inc_sessions_stmt = select(ChatSessionModel.id).where(
                ChatSessionModel.incident_id == incident_id
            )
            inc_session_ids = (await session.scalars(inc_sessions_stmt)).all()
            for s_id in inc_session_ids:
                if s_id not in binding_session_ids:
                    binding_session_ids.append(s_id)
        elif session_id:
            # Check if session_id belongs to an incident
            chat_session = await session.get(ChatSessionModel, session_id)
            if chat_session and chat_session.incident_id:
                inc_sessions_stmt = select(ChatSessionModel.id).where(
                    ChatSessionModel.incident_id == chat_session.incident_id
                )
                inc_session_ids = (await session.scalars(inc_sessions_stmt)).all()
                for s_id in inc_session_ids:
                    if s_id not in binding_session_ids:
                        binding_session_ids.append(s_id)

        if binding_session_ids:
            bindings_stmt = select(ChatChannelBindingModel).where(
                ChatChannelBindingModel.session_id.in_(binding_session_ids),
                ChatChannelBindingModel.channel == "TELEGRAM",
            )
            bindings = (await session.scalars(bindings_stmt)).all()

            # Group by chat_id and choose best reply anchor
            chat_map: dict[int, tuple[int | None, str | None]] = {}
            for b in bindings:
                try:
                    c_id = int(b.external_chat_id)
                except (ValueError, TypeError):
                    continue

                msg_id = None
                try:
                    msg_id = int(b.external_message_id)
                except (ValueError, TypeError):
                    pass

                # Preference for notification/discussion prompt as reply anchor
                is_anchor_kind = b.binding_kind in {
                    BindingKind.ALERT_NOTIFICATION.value,
                    BindingKind.DISCUSSION_PROMPT.value,
                    "ALERT_NOTIFICATION",
                    "DISCUSSION_PROMPT",
                }

                if c_id not in chat_map or (is_anchor_kind and msg_id is not None):
                    chat_map[c_id] = (msg_id, b.session_id)

            return [(c_id, anchor, s_id) for c_id, (anchor, s_id) in chat_map.items()]

        # Precedence 3: No durable correlation
        return []


def build_runtime_action_service(session: AsyncSession) -> ActionService:
    """Build an ActionService wired with TelegramActionTransitionRecorder."""
    recorder = TelegramActionTransitionRecorder()
    repository = ActionRepository(session, transition_recorder=recorder)
    return ActionService(session, repository=repository)
