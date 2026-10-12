"""Durable worker that runs Telegram messages through the shared chat graph."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
from typing import Any
from uuid import UUID



from aiops_its.agent.chat.graph import is_its_request
from aiops_its.agent.chat.schemas import ChatRequest
from aiops_its.agent.chat.service import ChatRunService
from aiops_its.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
)
from aiops_its.chat_sessions.repository import (
    SessionBusyError,
    SessionClosedError,
    SessionRepository,
)
from aiops_its.chat_sessions.service import SessionChatService
from aiops_its.notifications.telegram import (
    INCIDENT_ADVISE,
    INCIDENT_FIX,
    INCIDENT_RCA,
    TelegramClient,
    TelegramDeliveryReceipt,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.telegram_chat.api import _normalize_inbound_update, callback_is_acceptable
from aiops_its.telegram_chat.delivery import TelegramDeliveryError, TelegramTimelineDelivery
from aiops_its.telegram_chat.incidents import incident_is_its
from aiops_its.telegram_chat.its_field import its_enabled
from aiops_its.telegram_chat.its_presenter import ITS_ASK_CALLBACK_PREFIX, its_question_for
from aiops_its.telegram_chat.persistence import TelegramChatUpdateModel
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import TelegramUpdateState, parse_incident_quick
from aiops_its.platform_kernel.mongo import commit_unit, open_db

logger = get_logger("aiops_its.telegram_chat.worker")

_START_MESSAGE = (
    "Trợ lý vận hành AIOps-ITS\n"
    "Bạn có thể yêu cầu kiểm tra metrics, logs, cảnh báo, runbook hoặc các phiên kịch bản.\n"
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
_RESET_MESSAGE = "Ngữ cảnh hội thoại của bạn đã được làm mới (giữ nguyên target đã chọn)."
_NO_TARGET_MESSAGE = (
    "Vui lòng chọn target vận hành trước khi gửi tin nhắn.\n"
    "Dùng /targets để xem danh sách và /target <id> để chọn.\n"
    "Câu hỏi về tình trạng ITS (camera, tủ, switch…) không cần target: dùng /its hoặc hỏi thẳng."
)

_QUICK_ACK_KEY = "incident-quick-ack"

_INCIDENT_QUICK_REQUESTS: dict[str, tuple[str, str]] = {
    INCIDENT_FIX: (
        "🛠 AI đề xuất xử lý",
        "Dựa trên kết quả RCA của sự cố này, hãy chọn hành động khắc phục phù hợp nhất trên hệ thống "
        "(Kubernetes) và tạo yêu cầu hành động để tôi phê duyệt. Giải thích ngắn gọn lý do, rủi ro "
        "và cách kiểm chứng sau khi thực hiện.",
    ),
    INCIDENT_ADVISE: (
        "💡 Khuyến nghị xử lý",
        "Đây là sự cố thiết bị ITS ngoài hiện trường. Hãy đưa ra khuyến nghị xử lý từng bước cho đội "
        "kỹ thuật hiện trường: kiểm tra gì trước, thay thế hoặc khôi phục gì, cách xác nhận đã ổn. "
        "Chỉ tư vấn, KHÔNG tạo yêu cầu hành động thay đổi hệ thống.",
    ),
    INCIDENT_RCA: (
        "🔎 Phân tích sâu",
        "Phân tích sâu hơn nguyên nhân gốc của sự cố này: kiểm tra thêm metrics và logs liên quan, "
        "nêu các bằng chứng chính và những giả thuyết còn lại cần loại trừ.",
    ),
}


SUPPORTED_COMMANDS = frozenset({
    "/start",
    "/help",
    "/menu",
    "/targets",
    "/incidents",
    "/pending",
    "/new",
    "/reset",
    "/its",
})


from pymongo.asynchronous.database import AsyncDatabase


class _MongoSessionAdapter:
    def __init__(self, db: AsyncDatabase):
        self.db = db

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

    async def commit(self):
        pass

    async def rollback(self):
        pass

    def __getattr__(self, name):
        return getattr(self.db, name)

    def __getitem__(self, name):
        return self.db[name]


class _ToolMessageStore:
    def __init__(self, session_factory: Any) -> None:
        if isinstance(session_factory, AsyncDatabase):
            session_factory = _MongoSessionAdapter(session_factory)
        self.session_factory = session_factory

    async def save_tool_message(
        self, update_id: int, tool_call_id: str, telegram_message_id: str
    ) -> None:
        async with open_db(self.session_factory) as session:
            await TelegramChatRepository(session).save_tool_message(
                update_id, tool_call_id, telegram_message_id
            )

    async def get_tool_message(self, update_id: int, tool_call_id: str) -> str | None:
        async with open_db(self.session_factory) as session:
            return await TelegramChatRepository(session).get_tool_message(update_id, tool_call_id)


class TelegramChatWorker:
    def __init__(
        self,
        session_factory: Any,
        *,
        chat_service: ChatRunService | Any | None = None,
        session_chat_service: SessionChatService | Any | None = None,
        telegram_client: TelegramClient | Any | None = None,
        max_attempts: int | None = None,
        target_resolver: Any | None = None,
        context_builder: Any | None = None,
        command_service: Any | None = None,
        action_decision_service: Any | None = None,
    ) -> None:
        if isinstance(session_factory, AsyncDatabase):
            session_factory = _MongoSessionAdapter(session_factory)
        self.session_factory = session_factory
        from aiops_its.targets.resolver import OperationalTargetResolver

        self.target_resolver = target_resolver or OperationalTargetResolver()
        self.chat_service = chat_service or ChatRunService(
            session_factory=session_factory,
            target_resolver=self.target_resolver,
        )

        from aiops_its.chat_sessions.context import SessionContextBuilder

        self.context_builder = context_builder or SessionContextBuilder(
            session_factory=session_factory,
            target_resolver=self.target_resolver,
        )
        if session_chat_service is not None:
            self.session_chat_service = session_chat_service
        elif isinstance(chat_service, SessionChatService):
            self.session_chat_service = chat_service
        elif chat_service is not None:
            self.session_chat_service = chat_service
        else:
            self.session_chat_service = SessionChatService(
                session_factory=session_factory,
                context_builder=self.context_builder,
            )

        self.telegram_client = telegram_client or TelegramClient()
        self.max_attempts = max_attempts or settings.TELEGRAM_CHAT_MAX_ATTEMPTS
        self._claims_recovered = False
        self._last_update_id: int | None = None

        from aiops_its.telegram_chat.command_service import TelegramCommandService

        self.command_service = command_service or TelegramCommandService(
            session_factory=session_factory,
            telegram_client=self.telegram_client,
            target_resolver=self.target_resolver,
        )
        if action_decision_service is not None:
            self.action_decision_service = action_decision_service
        else:
            from aiops_its.telegram_chat.action_service import TelegramActionDecisionService
            from aiops_its.telegram_chat.authorization import TelegramOperatorAuthorizer

            authorizer = TelegramOperatorAuthorizer(settings.telegram_action_approver_user_ids)
            self.action_decision_service = TelegramActionDecisionService(
                session_factory=session_factory,
                telegram_client=self.telegram_client,
                authorizer=authorizer,
            )

    async def recover_stale_claims(self, lease_seconds: int = 300) -> int:
        async with open_db(self.session_factory) as session:
            recovered = await TelegramChatRepository(session).recover_stale_claims(lease_seconds)
        self._claims_recovered = True
        return recovered

    async def process_next(self) -> TelegramChatUpdateModel | None:
        if not self._claims_recovered:
            await self.recover_stale_claims()
        async with open_db(self.session_factory) as session:
            update = await TelegramChatRepository(session).claim_next()
        if update is None:
            return None

        try:
            # 0. One-tap incident buttons under an alert notification
            quick = parse_incident_quick(update.callback_data or "")
            if quick is not None:
                await self._handle_incident_quick(update, *quick)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            # 1. Callback query handling
            if update.callback_data and update.callback_data.startswith(ITS_ASK_CALLBACK_PREFIX):
                # "Ask AI" on an ITS node: run the chat graph as if the operator typed the question.
                await self._answer_callback(update)
                update.text = its_question_for(update.callback_data[len(ITS_ASK_CALLBACK_PREFIX) :])
                update.reply_to_message_id = None
            elif update.callback_data:
                if update.callback_data.startswith("ac:"):
                    if hasattr(self, "action_decision_service") and self.action_decision_service:
                        res = await self.action_decision_service.handle(update)
                        async with open_db(self.session_factory) as session:
                            await TelegramChatRepository(session).mark_completed(update.update_id)
                        update.state = TelegramUpdateState.COMPLETED.value
                        return res if isinstance(res, TelegramChatUpdateModel) else update
                    async with open_db(self.session_factory) as session:
                        await TelegramChatRepository(session).mark_completed(update.update_id)
                    update.state = TelegramUpdateState.COMPLETED.value
                    return update
                if update.callback_data.startswith(("menu:", "nav:")):
                    await self.command_service.handle_navigation(update)
                    update.state = TelegramUpdateState.COMPLETED.value
                    return update
                await self._handle_discussion_callback(update)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            # 2. Command handling
            text = (update.text or "").strip()
            # Group chats address commands as "/its@BotName"; route on the bare command.
            command = text.casefold().split(maxsplit=1)[0].split("@", 1)[0] if text else ""
            if command in SUPPORTED_COMMANDS or command.startswith("/target"):
                await self.command_service.handle_command(update, command)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            # 2.5 Reason reply handling
            if hasattr(self, "action_decision_service") and self.action_decision_service:
                if await self.action_decision_service.handle_reason_reply(update):
                    async with open_db(self.session_factory) as session:
                        await TelegramChatRepository(session).mark_completed(update.update_id)
                    update.state = TelegramUpdateState.COMPLETED.value
                    return update

            # 3. Session resolution for text message
            session_id, is_closed = await self._resolve_session(update)

            if is_closed and session_id:
                closed_msg = (
                    "Phiên xử lý sự cố này đã kết thúc (CLOSED).\n"
                    f"Bạn có thể xem lại toàn bộ biên bản tại Web Console:\n"
                    f"/assistant/{session_id}"
                )
                self._require_receipt(
                    await self.telegram_client.send_message(
                        str(update.chat_id),
                        closed_msg,
                        reply_to_message_id=str(update.message_id) if update.message_id else None,
                    )
                )
                async with open_db(self.session_factory) as session:
                    await TelegramChatRepository(session).mark_completed(update.update_id)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            if not session_id:
                self._require_receipt(
                    await self.telegram_client.send_message(str(update.chat_id), _NO_TARGET_MESSAGE)
                )
                async with open_db(self.session_factory) as session:
                    await TelegramChatRepository(session).mark_completed(update.update_id)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            # 4. Run chat graph with resolved session
            await self._run_graph(update, session_id=session_id)
            update.state = TelegramUpdateState.COMPLETED.value
            return update
        except TelegramDeliveryError as exc:
            await self._record_failure(
                update,
                error_code="TELEGRAM_DELIVERY_FAILED",
                retriable=exc.retriable,
                retry_after=exc.retry_after,
            )
            return update
        except Exception as exc:
            if isinstance(exc, SessionBusyError) or "busy" in str(exc).casefold():
                logger.info(
                    "Session %s is busy, marking update %s retrying",
                    getattr(exc, "active_run_id", "active"),
                    update.update_id,
                )
                await self._record_failure(
                    update,
                    error_code="SESSION_BUSY",
                    retriable=True,
                    retry_after=2.0,
                )
                return update

            logger.exception("Telegram chat run failed", extra={"update_id": update.update_id})
            await self._record_failure(
                update,
                error_code="CHAT_RUN_FAILED",
                retriable=True,
                retry_after=None,
            )
            return update

    async def _handle_callback_query(self, update: TelegramChatUpdateModel) -> None:
        if hasattr(self.telegram_client, "answer_callback_query"):
            try:
                await self.telegram_client.answer_callback_query(
                    callback_query_id=str(update.callback_query_id),
                    text="Đang kết nối vào phiên thảo luận sự cố…",
                )
            except Exception as ex:
                logger.warning("Failed to answer callback query %s: %s", update.callback_query_id, ex)

        raw_data = update.callback_data or ""
        if not raw_data.startswith("discuss:"):
            async with open_db(self.session_factory) as session:
                await TelegramChatRepository(session).mark_completed(update.update_id)
            return

        session_id = raw_data[len("discuss:"):].strip()
        try:
            UUID(session_id)
        except ValueError:
            logger.warning("Invalid UUID in callback data: %s", raw_data)
            async with open_db(self.session_factory) as session:
                await TelegramChatRepository(session).mark_completed(update.update_id)
            return

        async with open_db(self.session_factory) as session:
            cs_repo = SessionRepository(session)
            sess_repo = SessionRepository(session)

            is_bound = await cs_repo.is_session_bound_to_chat(session_id, str(update.chat_id))
            if not is_bound:
                logger.warning("Session %s is not bound to chat %s", session_id, update.chat_id)
                await TelegramChatRepository(session).mark_completed(update.update_id)
                return

            target_session = await sess_repo.get(session_id)
            if not target_session:
                await TelegramChatRepository(session).mark_completed(update.update_id)
                return

            if target_session.status == SessionStatus.CLOSED:
                closed_text = (
                    "Phiên xử lý sự cố này đã kết thúc (CLOSED).\n"
                    f"Bạn có thể xem lại toàn bộ biên bản tại Web Console:\n"
                    f"/assistant/{session_id}"
                )
                self._require_receipt(
                    await self.telegram_client.send_message(str(update.chat_id), closed_text)
                )
                await TelegramChatRepository(session).mark_completed(update.update_id)
                return

            title_display = target_session.title or session_id[:8]
            prompt_text = (
                f"💬 <b>Phiên thảo luận sự cố</b>\n<code>{html.escape(title_display)}</code>\n\n"
                "↩️ <i>Trả lời (Reply) tin nhắn này để hỏi AI hoặc chỉ đạo khắc phục sự cố.</i>"
            )
            receipt = await self.telegram_client.send_message(
                str(update.chat_id),
                prompt_text,
                reply_markup={"force_reply": True, "input_field_placeholder": "Hỏi AI về sự cố này…"},
                parse_mode="HTML",
            )
            prompt_msg_id = self._require_receipt(receipt)

            now = datetime.now(timezone.utc)
            await cs_repo.add_binding(
                session_id=session_id,
                chat_id=str(update.chat_id),
                message_id=str(prompt_msg_id),
                kind=BindingKind.DISCUSSION_PROMPT,
                notification_thread_id=None,
                now=now,
            )
            await TelegramChatRepository(session).mark_completed(update.update_id)
            await commit_unit(session)

    async def _resolve_session(
        self, update: TelegramChatUpdateModel
    ) -> tuple[str | None, bool]:
        """Resolve session_id and is_closed for incoming text update.

        Returns:
            (session_id, is_closed)
        """
        # 1. Reply to message resolution
        if update.reply_to_message_id:
            async with open_db(self.session_factory) as session:
                cs_repo = SessionRepository(session)
                binding = await cs_repo.resolve_binding(
                    chat_id=str(update.chat_id),
                    message_id=str(update.reply_to_message_id),
                )
                if binding is not None:
                    sess_repo = SessionRepository(session)
                    bound_session = await sess_repo.get(binding.session_id)
                    if bound_session is None or bound_session.status == SessionStatus.CLOSED:
                        return binding.session_id, True
                    return bound_session.id, False

        # 2. Unthreaded message -> look up active adhoc session
        async with open_db(self.session_factory) as session:
            tg_repo = TelegramChatRepository(session)
            sess_repo = SessionRepository(session)
            adhoc_id = await tg_repo.get_adhoc_session(update.chat_id, update.user_id)
            if adhoc_id:
                adhoc_sess = await sess_repo.get(adhoc_id)
                if adhoc_sess and adhoc_sess.status != SessionStatus.CLOSED:
                    if adhoc_sess.status == SessionStatus.ARCHIVED:
                        await sess_repo.activate(adhoc_sess.id, now=datetime.now(timezone.utc))
                        await commit_unit(session)
                    return adhoc_sess.id, False

            # If no active ad-hoc session exists:
            selected_target = await tg_repo.get_target(update.chat_id, update.user_id)
            field_question = its_enabled() and is_its_request(update.text or "")
            if not selected_target and not field_question:
                return None, False

            now = datetime.now(timezone.utc)
            # ITS field devices are not operational targets; they live in system scope.
            scope = (
                SessionScope(type=ScopeType.TARGET, target_id=selected_target)
                if selected_target
                else SessionScope(type=ScopeType.SYSTEM)
            )
            new_sess = await sess_repo.create_adhoc(
                actor_id=str(update.user_id),
                scope=scope,
                now=now,
                source=ActorSource.TELEGRAM,
                display_name=update.username or f"telegram:{update.user_id}",
            )
            await tg_repo.set_adhoc_session(update.chat_id, update.user_id, new_sess.id)
            await commit_unit(session)
            return new_sess.id, False

    async def _answer_callback(self, update: TelegramChatUpdateModel, text: str | None = None) -> None:
        if update.callback_query_id and hasattr(self.telegram_client, "answer_callback_query"):
            try:
                if text:
                    await self.telegram_client.answer_callback_query(str(update.callback_query_id), text)
                else:
                    await self.telegram_client.answer_callback_query(str(update.callback_query_id))
            except Exception as ex:
                logger.warning("Failed to answer callback query %s: %s", update.callback_query_id, ex)

    async def _handle_incident_quick(
        self, update: TelegramChatUpdateModel, verb: str, session_id: str
    ) -> None:
        """Run the incident session's agent with a preset request instead of a typed reply.

        ITS incidents are downgraded to advice: the field crew acts, the system never does.
        """
        async with open_db(self.session_factory) as session:
            sess_repo = SessionRepository(session)
            bound = await sess_repo.is_session_bound_to_chat(session_id, str(update.chat_id))
            target_session = await sess_repo.get(session_id) if bound else None
            its_incident = bool(
                target_session
                and target_session.incident_id
                and await incident_is_its(session, target_session.incident_id)
            )

        if target_session is None:
            await self._answer_callback(update, "Phiên sự cố không tồn tại hoặc không thuộc nhóm chat này.")
            async with open_db(self.session_factory) as session:
                await TelegramChatRepository(session).mark_completed(update.update_id)
            return

        if target_session.status == SessionStatus.CLOSED:
            await self._answer_callback(update, "Sự cố đã đóng.")
            self._require_receipt(
                await self.telegram_client.send_message(
                    str(update.chat_id),
                    "Phiên xử lý sự cố này đã kết thúc (CLOSED).\n"
                    f"Xem lại biên bản tại Web Console: /assistant/{session_id}",
                )
            )
            async with open_db(self.session_factory) as session:
                await TelegramChatRepository(session).mark_completed(update.update_id)
            return

        if verb == INCIDENT_FIX and its_incident:
            verb = INCIDENT_ADVISE
        label, question = _INCIDENT_QUICK_REQUESTS[verb]
        await self._answer_callback(update, f"{label}…")

        # Retries of the same update must not repeat the acknowledgement.
        ack_store = _ToolMessageStore(self.session_factory)
        if await ack_store.get_tool_message(update.update_id, _QUICK_ACK_KEY) is None:
            operator = f"@{update.username}" if update.username else f"User {update.user_id}"
            ack_id = self._require_receipt(
                await self.telegram_client.send_message(
                    str(update.chat_id),
                    f"{html.escape(label)} · yêu cầu bởi <b>{html.escape(operator)}</b>\n"
                    "<i>AI đang xử lý, kết quả sẽ hiển thị bên dưới…</i>",
                    reply_to_message_id=str(update.message_id) if update.message_id else None,
                    parse_mode="HTML",
                )
            )
            await ack_store.save_tool_message(update.update_id, _QUICK_ACK_KEY, ack_id)
        update.text = question
        update.reply_to_message_id = None
        await self._run_graph(update, session_id=session_id)

    async def _handle_discussion_callback(self, update: TelegramChatUpdateModel) -> None:
        await self._handle_callback_query(update)

    async def _handle_command(self, update: TelegramChatUpdateModel, command: str) -> None:
        await self.command_service.handle_command(update, command)

    async def _run_graph(self, update: TelegramChatUpdateModel, *, session_id: str) -> None:
        delivery = TelegramTimelineDelivery(
            self.telegram_client,
            _ToolMessageStore(self.session_factory),
            chat_id=update.chat_id,
            update_id=update.update_id,
        )

        run_id: str | None = None
        failed = False

        if hasattr(self.session_chat_service, "prepare"):
            actor = ChatActor(
                source=ActorSource.TELEGRAM,
                actor_id=str(update.user_id),
                display_name=update.username or f"telegram:{update.user_id}",
            )
            prepared = await self.session_chat_service.prepare(
                session_id=session_id,
                actor=actor,
                message=update.text or "",
            )
            run_id = prepared.run.id

            async for event in self.session_chat_service.events(prepared):
                await delivery.consume(event)
                failed = failed or event.type == "error"
        else:
            async with open_db(self.session_factory) as session:
                repository = TelegramChatRepository(session)
                target_id = await repository.get_target(update.chat_id, update.user_id) or "system"
                history = await repository.get_history(
                    update.chat_id,
                    update.user_id,
                    limit=20,
                    exclude_update_id=update.update_id,
                )
                await repository.add_history_message(
                    chat_id=update.chat_id,
                    user_id=update.user_id,
                    role="user",
                    content=update.text or "",
                    source_update_id=update.update_id,
                )
                await commit_unit(session)

            async for event in self.chat_service.events(
                ChatRequest(target_id=target_id, message=update.text or "", history=history)
            ):
                run_id = str(event.run_id)
                await delivery.consume(event)
                failed = failed or event.type == "error"

        await delivery.flush()
        if failed:
            raise RuntimeError("chat graph emitted an error event")

        now = datetime.now(timezone.utc)
        async with open_db(self.session_factory) as session:
            if delivery.answer_message_id and session_id:
                cs_repo = SessionRepository(session)
                await cs_repo.add_binding(
                    session_id=session_id,
                    chat_id=str(update.chat_id),
                    message_id=str(delivery.answer_message_id),
                    kind=BindingKind.ASSISTANT_REPLY,
                    notification_thread_id=None,
                    now=now,
                )

            repository = TelegramChatRepository(session)
            if delivery.answer:
                await repository.add_history_message(
                    chat_id=update.chat_id,
                    user_id=update.user_id,
                    role="assistant",
                    content=delivery.answer,
                    source_update_id=update.update_id,
                    run_id=run_id,
                )
            await commit_unit(session)
            await repository.mark_completed(update.update_id, run_id=run_id)

    @staticmethod
    def _require_receipt(receipt: TelegramDeliveryReceipt) -> str:
        if receipt.status == "SENT" and receipt.message_id:
            return receipt.message_id
        raise TelegramDeliveryError(
            receipt.error or "Telegram delivery failed",
            retriable=receipt.status == "RETRYING",
            retry_after=receipt.retry_after,
        )

    async def _record_failure(
        self,
        update: TelegramChatUpdateModel,
        *,
        error_code: str,
        retriable: bool,
        retry_after: float | None,
    ) -> None:
        async with open_db(self.session_factory) as session:
            repository = TelegramChatRepository(session)
            if retriable and update.attempts < self.max_attempts:
                delay = retry_after if retry_after is not None else min(2 ** max(update.attempts - 1, 0), 60)
                await repository.mark_retrying(
                    update.update_id, error_code=error_code, delay_seconds=delay
                )
                update.state = TelegramUpdateState.RETRYING.value
            else:
                await repository.mark_failed(update.update_id, error_code=error_code)
                update.state = TelegramUpdateState.FAILED.value

    async def poll_external_updates(self) -> None:
        if settings.TELEGRAM_WEBHOOK_URL:
            return
        if self._last_update_id is None:
            async with open_db(self.session_factory) as session:
                self._last_update_id = await TelegramChatRepository(session).get_max_update_id()

        offset = (self._last_update_id + 1) if self._last_update_id is not None else None
        updates = await self.telegram_client.get_updates(offset=offset, timeout=2)
        if not updates:
            return
        for item in updates:
            up_id = item.get("update_id")
            if up_id is not None:
                self._last_update_id = max(self._last_update_id or 0, up_id)
            message = _normalize_inbound_update(item)
            if message is None:
                continue
            allowed_chats = settings.telegram_allowed_chat_ids
            allowed_users = settings.telegram_allowed_user_ids
            if not allowed_chats and settings.TELEGRAM_CHAT_ID:
                try:
                    allowed_chats = frozenset([int(settings.TELEGRAM_CHAT_ID)])
                except ValueError:
                    pass
            if not allowed_users and settings.TELEGRAM_CHAT_ID:
                try:
                    allowed_users = frozenset([int(settings.TELEGRAM_CHAT_ID)])
                except ValueError:
                    pass
            if allowed_chats and message.chat_id not in allowed_chats:
                logger.warning(f"Rejected message from unauthorized chat_id={message.chat_id}")
                continue
            if allowed_users and message.user_id not in allowed_users:
                logger.warning(f"Rejected message from unauthorized user_id={message.user_id}")
                continue
            async with open_db(self.session_factory) as session:
                if not await callback_is_acceptable(session, message):
                    continue
                await TelegramChatRepository(session).enqueue(message)

    async def run_loop(self, poll_interval_seconds: float | None = None) -> None:
        interval = poll_interval_seconds or settings.TELEGRAM_CHAT_POLL_INTERVAL_SECONDS
        await self.recover_stale_claims()
        logger.info("Starting Telegram chat worker polling loop")
        while True:
            try:
                await self.poll_external_updates()
                processed = await self.process_next()
                if processed is None:
                    await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Telegram chat worker polling pass failed")
                await asyncio.sleep(interval)
