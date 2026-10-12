"""Guided Command Center command and navigation service for Telegram."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from uuid import UUID



from aiops_its.actions.domain import ActionRequest, ActionState
from aiops_its.actions.repository import ActionRepository
from aiops_its.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
)
from aiops_its.chat_sessions.repository import IncidentRepository, SessionRepository
from aiops_its.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.targets.models import OperationalTargetSummary
from aiops_its.targets.resolver import OperationalTargetResolver
from aiops_its.telegram_chat.action_models import TelegramActionCallbackModel, TelegramActionCardModel
from aiops_its.telegram_chat.action_presenter import ActionCardCallbacks, render_action_card
from aiops_its.telegram_chat.action_repository import TelegramActionCardRepository
from aiops_its.telegram_chat.commands import matches_target_callback
from aiops_its.telegram_chat.delivery import TelegramDeliveryError
from aiops_its.telegram_chat.incidents import incident_is_its
from aiops_its.telegram_chat.its_field import ItsFieldViews, its_enabled
from aiops_its.telegram_chat.its_presenter import ITS_MENU_CALLBACK, ITS_NODE_CALLBACK_PREFIX
from aiops_its.telegram_chat.menu_presenter import (
    TelegramView,
    render_command_center,
    render_incident_card,
    render_incident_list,
    render_pending_actions,
    render_target_list,
)
from aiops_its.telegram_chat.persistence import TelegramChatUpdateModel
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.platform_kernel.mongo import commit_unit, open_db

logger = get_logger("aiops_its.telegram_chat.command_service")

_START_MESSAGE = (
    "Trợ lý vận hành AIOps-ITS\n"
    "Bạn có thể yêu cầu kiểm tra metrics, logs, cảnh báo, runbook hoặc các phiên kịch bản.\n"
    "Tình trạng ITS: /its, hoặc hỏi thẳng, ví dụ \"Tại sao CAM-02 chết?\".\n"
    "Các lệnh đọc dữ liệu được thực thi tự động; mọi hành động thay đổi hệ thống đều cần được phê duyệt."
)
_HELP_MESSAGE = (
    "Lệnh hỗ trợ AIOps-ITS\n"
    "/start — giới thiệu khả năng và cơ chế phê duyệt\n"
    "/menu — mở trung tâm vận hành\n"
    "/targets — danh sách target vận hành\n"
    "/incidents — xem sự cố đang mở\n"
    "/pending — xem hành động chờ duyệt\n"
    "/its — tình trạng ITS (camera, cảm biến, tủ, switch, uplink)\n"
    "/new — khởi tạo phiên trao đổi mới\n"
    "/help — hiển thị hướng dẫn sử dụng"
)
_ITS_DISABLED_MESSAGE = "Module ITS chưa được bật (ITS_MODULE_ENABLED=false)."
_RESET_MESSAGE = "Ngữ cảnh hội thoại của bạn đã được làm mới (giữ nguyên target đã chọn)."
_NEW_SESSION_MESSAGE = "Đã khởi tạo phiên hội thoại mới."

_TARGET_NAV_RE = re.compile(r"^nav:target:([0-9a-f]{16})$")
_INCIDENT_NAV_RE = re.compile(r"^nav:incident:([A-Za-z0-9_-]{1,64})$")
_ACTION_NAV_RE = re.compile(r"^nav:action:([A-Za-z0-9_-]{1,64})$")
_ITS_NODE_NAV_RE = re.compile(r"^nav:its:([A-Za-z0-9][A-Za-z0-9_.-]{0,47})$")


class TelegramCommandService:
    """Handles Guided Command Center native commands and navigation callbacks."""

    def __init__(
        self,
        session_factory: Any,
        telegram_client: TelegramClient,
        target_resolver: OperationalTargetResolver,
        its_views: ItsFieldViews | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.telegram_client = telegram_client
        self.target_resolver = target_resolver
        self.its_views = its_views or ItsFieldViews(session_factory)

    async def handle_command(self, update: TelegramChatUpdateModel, command: str) -> bool:
        """Handle a supported slash command."""
        handlers = self._command_handlers()
        handler = handlers.get(command)
        if handler is None and command.startswith("/target"):
            handler = self._cmd_target

        if handler is None:
            return False

        await handler(update)
        async with open_db(self.session_factory) as session:
            await TelegramChatRepository(session).mark_completed(update.update_id)
        return True

    async def handle_navigation(self, update: TelegramChatUpdateModel) -> bool:
        """Handle menu: and nav: callbacks."""
        if update.callback_query_id and hasattr(self.telegram_client, "answer_callback_query"):
            try:
                await self.telegram_client.answer_callback_query(str(update.callback_query_id))
            except Exception as ex:
                logger.warning("Failed to answer callback query %s: %s", update.callback_query_id, ex)

        data = update.callback_data or ""
        handler = self._navigation_handler(data)
        if handler is None:
            return False

        await handler(update, data)
        async with open_db(self.session_factory) as session:
            await TelegramChatRepository(session).mark_completed(update.update_id)
        return True

    def _command_handlers(self) -> dict[str, Any]:
        return {
            "/start": self._cmd_start,
            "/help": self._cmd_help,
            "/menu": self._cmd_menu,
            "/targets": self._cmd_targets,
            "/incidents": self._cmd_incidents,
            "/pending": self._cmd_pending,
            "/new": self._cmd_new,
            "/reset": self._cmd_reset,
            "/target": self._cmd_target,
            "/its": self._cmd_its,
        }

    def _navigation_handler(self, data: str) -> Any | None:
        if data == "menu:center":
            return self._nav_menu_center
        if data == "menu:targets":
            return self._nav_menu_targets
        if data == "menu:incidents":
            return self._nav_menu_incidents
        if data == "menu:pending":
            return self._nav_menu_pending
        if data == "menu:new":
            return self._nav_menu_new
        if _TARGET_NAV_RE.match(data):
            return self._nav_target
        if _INCIDENT_NAV_RE.match(data):
            return self._nav_incident
        if _ACTION_NAV_RE.match(data):
            return self._nav_action
        if data == ITS_MENU_CALLBACK:
            return self._nav_its
        if _ITS_NODE_NAV_RE.match(data):
            return self._nav_its_node
        return None

    # --- Command Handlers ---

    async def _cmd_start(self, update: TelegramChatUpdateModel) -> None:
        await self._show_command_center(update, is_edit=False, lead_text=_START_MESSAGE)

    async def _cmd_help(self, update: TelegramChatUpdateModel) -> None:
        await self._send_text(update.chat_id, _HELP_MESSAGE)

    async def _cmd_menu(self, update: TelegramChatUpdateModel) -> None:
        await self._show_command_center(update, is_edit=False)

    async def _cmd_targets(self, update: TelegramChatUpdateModel) -> None:
        targets = await self.target_resolver.list_targets()
        view = render_target_list(targets)
        await self._send_view(update.chat_id, view)

    async def _cmd_incidents(self, update: TelegramChatUpdateModel) -> None:
        async with open_db(self.session_factory) as session:
            actor = self._make_actor(update)
            sess_repo = SessionRepository(session)
            sessions, _ = await sess_repo.list_visible(
                actor=actor,
                kind=SessionKind.INCIDENT,
                status=SessionStatus.ACTIVE,
                limit=5,
            )
        view = render_incident_list(sessions)
        await self._send_view(update.chat_id, view)

    async def _cmd_pending(self, update: TelegramChatUpdateModel) -> None:
        now = datetime.now(timezone.utc)
        async with open_db(self.session_factory) as session:
            actions = await self._get_pending_actions_for_chat(session, update.chat_id, now)
        view = render_pending_actions(actions[:5], now)
        await self._send_view(update.chat_id, view)

    async def _cmd_new(self, update: TelegramChatUpdateModel) -> None:
        await self._create_new_session(update, is_reset=False)

    async def _cmd_reset(self, update: TelegramChatUpdateModel) -> None:
        await self._create_new_session(update, is_reset=True)

    async def _cmd_its(self, update: TelegramChatUpdateModel) -> None:
        if not its_enabled():
            await self._send_text(update.chat_id, _ITS_DISABLED_MESSAGE)
            return
        await self._send_view(update.chat_id, await self.its_views.overview())

    async def _cmd_target(self, update: TelegramChatUpdateModel) -> None:
        parts = (update.text or "").strip().split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await self._send_text(update.chat_id, "Vui lòng chỉ định target. Ví dụ: /target hotel-reservation")
            return

        target_id = parts[1].strip()
        try:
            await self.target_resolver.resolve(target_id)
            await self._apply_target_selection(update, target_id)
            await self._send_text(update.chat_id, f"Đã chọn target vận hành: {target_id}")
        except Exception:
            await self._send_text(update.chat_id, f"Target '{target_id}' không hợp lệ hoặc không tìm thấy.")

    # --- Navigation Handlers ---

    async def _nav_menu_center(self, update: TelegramChatUpdateModel, data: str) -> None:
        await self._show_command_center(update, is_edit=True)

    async def _nav_menu_targets(self, update: TelegramChatUpdateModel, data: str) -> None:
        targets = await self.target_resolver.list_targets()
        view = render_target_list(targets)
        await self._send_or_edit_view(update, view)

    async def _nav_menu_incidents(self, update: TelegramChatUpdateModel, data: str) -> None:
        async with open_db(self.session_factory) as session:
            actor = self._make_actor(update)
            sess_repo = SessionRepository(session)
            sessions, _ = await sess_repo.list_visible(
                actor=actor,
                kind=SessionKind.INCIDENT,
                status=SessionStatus.ACTIVE,
                limit=5,
            )
        view = render_incident_list(sessions)
        await self._send_or_edit_view(update, view)

    async def _nav_menu_pending(self, update: TelegramChatUpdateModel, data: str) -> None:
        now = datetime.now(timezone.utc)
        async with open_db(self.session_factory) as session:
            actions = await self._get_pending_actions_for_chat(session, update.chat_id, now)
        view = render_pending_actions(actions[:5], now)
        await self._send_or_edit_view(update, view)

    async def _nav_menu_new(self, update: TelegramChatUpdateModel, data: str) -> None:
        await self._create_new_session(update, is_reset=False)

    async def _nav_its(self, update: TelegramChatUpdateModel, data: str) -> None:
        if not its_enabled():
            await self._send_text(update.chat_id, _ITS_DISABLED_MESSAGE)
            return
        await self._send_or_edit_view(update, await self.its_views.overview())

    async def _nav_its_node(self, update: TelegramChatUpdateModel, data: str) -> None:
        if not its_enabled():
            await self._send_text(update.chat_id, _ITS_DISABLED_MESSAGE)
            return
        node_id = data[len(ITS_NODE_CALLBACK_PREFIX) :]
        view = await self.its_views.node(node_id)
        if view is None:
            await self._send_text(update.chat_id, f"Không tìm thấy nút ITS {node_id} trong topology.")
            return
        await self._send_or_edit_view(update, view)

    async def _nav_target(self, update: TelegramChatUpdateModel, data: str) -> None:
        match = _TARGET_NAV_RE.match(data)
        if not match:
            return
        token = match.group(1)
        targets = await self.target_resolver.list_targets()
        matched_target: OperationalTargetSummary | None = None
        for t in targets:
            if matches_target_callback(t.target_id, token):
                matched_target = t
                break

        if matched_target is None:
            await self._send_text(update.chat_id, "Target không hợp lệ hoặc đã thay đổi.")
            return

        await self._apply_target_selection(update, matched_target.target_id)
        await self._send_text(update.chat_id, f"Đã chọn target vận hành: {matched_target.target_id}")

    async def _nav_incident(self, update: TelegramChatUpdateModel, data: str) -> None:
        match = _INCIDENT_NAV_RE.match(data)
        if not match:
            return
        session_id = match.group(1)

        async with open_db(self.session_factory) as session:
            sess_repo = SessionRepository(session)
            target_session = await sess_repo.get(session_id)
            if not target_session:
                return

            if target_session.status == SessionStatus.CLOSED:
                closed_text = (
                    "Phiên xử lý sự cố này đã kết thúc (CLOSED).\n"
                    f"Bạn có thể xem lại toàn bộ biên bản tại Web Console:\n"
                    f"/assistant/{session_id}"
                )
                await self._send_text(update.chat_id, closed_text)
                return

            incident = (
                await IncidentRepository(session).get(target_session.incident_id)
                if target_session.incident_id
                else None
            )
            its = bool(incident and await incident_is_its(session, incident.id))
            view = render_incident_card(
                target_session, its=its, opened_at=incident.opened_at if incident else None
            )
            receipt = await self._send_or_edit_view(update, view)

            # Binding the card lets its buttons pass the bound-chat check and routes replies
            # to the incident session.
            await sess_repo.add_binding(
                session_id=session_id,
                chat_id=str(update.chat_id),
                message_id=str(receipt.message_id),
                kind=BindingKind.DISCUSSION_PROMPT,
                notification_thread_id=None,
                now=datetime.now(timezone.utc),
            )
            await commit_unit(session)

    async def _nav_action(self, update: TelegramChatUpdateModel, data: str) -> None:
        match = _ACTION_NAV_RE.match(data)
        if not match:
            return
        action_id = match.group(1)

        now = datetime.now(timezone.utc)
        async with open_db(self.session_factory) as session:
            request = await ActionRepository(session).get(action_id)
            if request is None:
                await self._send_text(update.chat_id, "Hành động không tồn tại hoặc đã hết hạn.")
                return

            card_repo = TelegramActionCardRepository(session)
            card = await card_repo.get_for_action_chat(action_id, update.chat_id)
            if card is None and request.state == ActionState.AWAITING_APPROVAL:
                card = await card_repo.get_or_create_card(
                    action_request_id=action_id,
                    session_id=(request.source_correlation_ids or {}).get("session_id"),
                    chat_id=update.chat_id,
                    reply_to_message_id=None,
                    desired_lock_version=request.lock_version,
                    now=now,
                )
                if hasattr(session, "flush"):
                    await session.flush()

            callbacks = ActionCardCallbacks()
            if card is not None:
                # This message becomes the live card: retire buttons on the previous copy so a
                # decision can only be taken from one place, then mint fresh ones.
                if hasattr(card_repo, "callbacks_col"):
                    await card_repo.callbacks_col.delete_many(
                        {
                            "card_id": str(card.id),
                            "consumed_at": None,
                            "prompt_message_id": None,
                        }
                    )
                card.message_id = None
                # Delivered by hand here, so the card worker must not send a second copy.
                card.delivery_state = "DELIVERED"
                card.rendered_action_lock_version = request.lock_version
                card.rendered_state = request.state.value
                card.updated_at = now
                if hasattr(card_repo, "cards_col"):
                    await card_repo.cards_col.update_one(
                        {"_id": str(card.id)},
                        {
                            "$set": {
                                "message_id": None,
                                "delivery_state": "DELIVERED",
                                "rendered_action_lock_version": request.lock_version,
                                "rendered_state": request.state.value,
                                "updated_at": now,
                            }
                        },
                    )
                callbacks = await card_repo.ensure_callbacks_for_state(card, request, now=now)
                await commit_unit(session)

            view = render_action_card(request, callbacks, now)
            receipt = await self._send_view(update.chat_id, view)
            if card is not None and receipt.message_id:
                card.message_id = int(receipt.message_id)
                if hasattr(card_repo, "cards_col"):
                    await card_repo.cards_col.update_one(
                        {"_id": str(card.id)},
                        {"$set": {"message_id": int(receipt.message_id)}},
                    )
                await commit_unit(session)

    # --- Domain Helpers ---

    async def _show_command_center(
        self,
        update: TelegramChatUpdateModel,
        *,
        is_edit: bool,
        lead_text: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        async with open_db(self.session_factory) as session:
            tg_repo = TelegramChatRepository(session)
            target_id = await tg_repo.get_target(update.chat_id, update.user_id)
            current_target: OperationalTargetSummary | None = None
            if target_id:
                try:
                    current_target = await self.target_resolver.resolve(target_id)
                except Exception:
                    current_target = None

            actor = self._make_actor(update)
            sess_repo = SessionRepository(session)
            sessions, _ = await sess_repo.list_visible(
                actor=actor,
                kind=SessionKind.INCIDENT,
                status=SessionStatus.ACTIVE,
                limit=50,
            )
            incident_count = len(sessions)

            pending_actions = await self._get_pending_actions_for_chat(session, update.chat_id, now)
            pending_count = len(pending_actions)

        view = render_command_center(current_target, incident_count, pending_count, its_enabled=its_enabled())
        if lead_text:
            view = TelegramView(
                text=f"{lead_text}\n\n{view.text}",
                reply_markup=view.reply_markup,
            )
        if is_edit:
            await self._send_or_edit_view(update, view)
        else:
            await self._send_view(update.chat_id, view)

    async def _apply_target_selection(self, update: TelegramChatUpdateModel, target_id: str) -> None:
        async with open_db(self.session_factory) as session:
            tg_repo = TelegramChatRepository(session)
            await tg_repo.set_target(update.chat_id, update.user_id, target_id)

            old_adhoc_id = await tg_repo.get_adhoc_session(update.chat_id, update.user_id)
            sess_repo = SessionRepository(session)
            now = datetime.now(timezone.utc)
            if old_adhoc_id:
                old_sess = await sess_repo.get(old_adhoc_id)
                if old_sess and old_sess.status == SessionStatus.ACTIVE:
                    await sess_repo.archive(old_sess.id, now=now)

            scope = SessionScope(type=ScopeType.TARGET, target_id=target_id)
            new_sess = await sess_repo.create_adhoc(
                actor_id=str(update.user_id),
                scope=scope,
                now=now,
                source=ActorSource.TELEGRAM,
                display_name=update.username or f"telegram:{update.user_id}",
            )
            await tg_repo.set_adhoc_session(update.chat_id, update.user_id, new_sess.id)
            await commit_unit(session)

    async def _create_new_session(self, update: TelegramChatUpdateModel, *, is_reset: bool) -> None:
        async with open_db(self.session_factory) as session:
            tg_repo = TelegramChatRepository(session)
            if is_reset:
                await tg_repo.reset_history(update.chat_id, update.user_id)
            selected_target = await tg_repo.get_target(update.chat_id, update.user_id)

            old_adhoc_id = await tg_repo.get_adhoc_session(update.chat_id, update.user_id)
            sess_repo = SessionRepository(session)
            now = datetime.now(timezone.utc)
            if old_adhoc_id:
                old_sess = await sess_repo.get(old_adhoc_id)
                if old_sess and old_sess.status == SessionStatus.ACTIVE:
                    await sess_repo.archive(old_sess.id, now=now)

            if selected_target:
                scope = SessionScope(type=ScopeType.TARGET, target_id=selected_target)
            else:
                scope = SessionScope(type=ScopeType.SYSTEM)

            new_sess = await sess_repo.create_adhoc(
                actor_id=str(update.user_id),
                scope=scope,
                now=now,
                source=ActorSource.TELEGRAM,
                display_name=update.username or f"telegram:{update.user_id}",
            )
            await commit_unit(session)

        text = _RESET_MESSAGE if is_reset else _NEW_SESSION_MESSAGE
        await self._send_text(update.chat_id, text)

    async def _get_pending_actions_for_chat(
        self, session: Any, chat_id: int, now: datetime
    ) -> list[ActionRequest]:
        action_repo = ActionRepository(session)
        all_pending = await action_repo.list(state=ActionState.AWAITING_APPROVAL)
        valid_pending = [a for a in all_pending if a.expires_at > now]

        card_repo = TelegramActionCardRepository(session)
        card_action_ids: set[str] = set()
        if hasattr(card_repo, "cards_col"):
            cursor = card_repo.cards_col.find(
                {"chat_id": int(chat_id)},
                {"action_request_id": 1},
            )
            async for doc in cursor:
                req_id = doc.get("action_request_id")
                if req_id is not None:
                    card_action_ids.add(str(req_id))

        filtered: list[ActionRequest] = []
        for a in valid_pending:
            if str(a.id) in card_action_ids or self._is_action_routed_to_chat(a, chat_id):
                filtered.append(a)
        return filtered

    @staticmethod
    def _is_action_routed_to_chat(action: ActionRequest, chat_id: int) -> bool:
        if not action.source_correlation_ids:
            return False
        return str(action.source_correlation_ids.get("chat_id", "")) == str(chat_id)

    @staticmethod
    def _make_actor(update: TelegramChatUpdateModel) -> ChatActor:
        return ChatActor(
            source=ActorSource.TELEGRAM,
            actor_id=str(update.user_id),
            display_name=update.username or f"telegram:{update.user_id}",
        )

    # --- Transport Helpers ---

    async def _send_text(self, chat_id: int, text: str) -> TelegramDeliveryReceipt:
        return _delivered(await self.telegram_client.send_message(str(chat_id), text))

    async def _send_view(self, chat_id: int, view: TelegramView) -> TelegramDeliveryReceipt:
        return _delivered(
            await self.telegram_client.send_message(
                str(chat_id),
                view.text,
                reply_markup=view.reply_markup,
                parse_mode="HTML",
            )
        )

    async def _send_or_edit_view(
        self, update: TelegramChatUpdateModel, view: TelegramView
    ) -> TelegramDeliveryReceipt:
        if update.message_id and hasattr(self.telegram_client, "edit_message"):
            try:
                return _delivered(
                    await self.telegram_client.edit_message(
                        str(update.chat_id),
                        str(update.message_id),
                        view.text,
                        reply_markup=view.reply_markup,
                        parse_mode="HTML",
                    )
                )
            except Exception as ex:
                logger.warning("edit_message failed, falling back to send_message: %s", ex)

        return await self._send_view(update.chat_id, view)


def _delivered(receipt: TelegramDeliveryReceipt) -> TelegramDeliveryReceipt:
    """Raise on a failed send so the worker records the update for retry instead of completing it."""
    if receipt.status == "SENT":
        return receipt
    raise TelegramDeliveryError(
        receipt.error or "Telegram delivery failed",
        retriable=receipt.status == "RETRYING",
        retry_after=receipt.retry_after,
    )
