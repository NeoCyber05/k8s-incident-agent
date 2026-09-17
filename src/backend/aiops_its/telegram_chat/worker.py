"""Durable worker that runs Telegram messages through the shared chat graph."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
from aiops_its.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.telegram_chat.delivery import TelegramDeliveryError, TelegramTimelineDelivery
from aiops_its.telegram_chat.persistence import TelegramChatUpdateModel
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import TelegramUpdateState

logger = get_logger("aiops_its.telegram_chat.worker")

_START_MESSAGE = (
    "Trợ lý vận hành AIOps-ITS\n"
    "Bạn có thể yêu cầu kiểm tra metrics, logs, cảnh báo, runbook hoặc các phiên kịch bản. "
    "Trợ lý chỉ sử dụng công cụ đọc dữ liệu."
)
_HELP_MESSAGE = (
    "Lệnh hỗ trợ AIOps-ITS\n"
    "/start — giới thiệu khả năng\n"
    "/help — hiển thị hướng dẫn\n"
    "/targets — danh sách target vận hành\n"
    "/target <id> — chọn target vận hành\n"
    "/new — khởi tạo phiên hội thoại mới\n"
    "/reset — làm mới ngữ cảnh hội thoại (giữ nguyên target đã chọn)"
)
_RESET_MESSAGE = "Ngữ cảnh hội thoại của bạn đã được làm mới (giữ nguyên target đã chọn)."
_NO_TARGET_MESSAGE = (
    "Vui lòng chọn target vận hành trước khi gửi tin nhắn.\n"
    "Dùng /targets để xem danh sách và /target <id> để chọn."
)


class _ToolMessageStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def save_tool_message(
        self, update_id: int, tool_call_id: str, telegram_message_id: str
    ) -> None:
        async with self.session_factory() as session:
            await TelegramChatRepository(session).save_tool_message(
                update_id, tool_call_id, telegram_message_id
            )

    async def get_tool_message(self, update_id: int, tool_call_id: str) -> str | None:
        async with self.session_factory() as session:
            return await TelegramChatRepository(session).get_tool_message(update_id, tool_call_id)


class TelegramChatWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        chat_service: ChatRunService | Any | None = None,
        session_chat_service: SessionChatService | Any | None = None,
        telegram_client: TelegramClient | Any | None = None,
        max_attempts: int | None = None,
        target_resolver: Any | None = None,
        context_builder: Any | None = None,
    ) -> None:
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

    async def recover_stale_claims(self, lease_seconds: int = 300) -> int:
        async with self.session_factory() as session:
            recovered = await TelegramChatRepository(session).recover_stale_claims(lease_seconds)
        self._claims_recovered = True
        return recovered

    async def process_next(self) -> TelegramChatUpdateModel | None:
        if not self._claims_recovered:
            await self.recover_stale_claims()
        async with self.session_factory() as session:
            update = await TelegramChatRepository(session).claim_next()
        if update is None:
            return None

        try:
            # 1. Callback query handling
            if update.callback_query_id and update.callback_data:
                await self._handle_callback_query(update)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            # 2. Command handling
            text = (update.text or "").strip()
            command = text.casefold().split(maxsplit=1)[0] if text else ""
            if command in {"/start", "/help", "/reset", "/new", "/targets"} or command.startswith("/target"):
                await self._handle_command(update, command)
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
                async with self.session_factory() as session:
                    await TelegramChatRepository(session).mark_completed(update.update_id)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            if not session_id:
                self._require_receipt(
                    await self.telegram_client.send_message(str(update.chat_id), _NO_TARGET_MESSAGE)
                )
                async with self.session_factory() as session:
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
            async with self.session_factory() as session:
                await TelegramChatRepository(session).mark_completed(update.update_id)
            return

        session_id = raw_data[len("discuss:"):].strip()
        try:
            UUID(session_id)
        except ValueError:
            logger.warning("Invalid UUID in callback data: %s", raw_data)
            async with self.session_factory() as session:
                await TelegramChatRepository(session).mark_completed(update.update_id)
            return

        async with self.session_factory() as session:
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
                f"Đang kết nối vào phiên thảo luận sự cố [{title_display}].\n"
                "Hãy trả lời tin nhắn này (Reply) để trao đổi hoặc chỉ đạo khắc phục sự cố."
            )
            receipt = await self.telegram_client.send_message(
                str(update.chat_id),
                prompt_text,
                reply_markup={"force_reply": True},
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
            await session.commit()

    async def _resolve_session(
        self, update: TelegramChatUpdateModel
    ) -> tuple[str | None, bool]:
        """Resolve session_id and is_closed for incoming text update.

        Returns:
            (session_id, is_closed)
        """
        # 1. Reply to message resolution
        if update.reply_to_message_id:
            async with self.session_factory() as session:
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
        async with self.session_factory() as session:
            tg_repo = TelegramChatRepository(session)
            sess_repo = SessionRepository(session)
            adhoc_id = await tg_repo.get_adhoc_session(update.chat_id, update.user_id)
            if adhoc_id:
                adhoc_sess = await sess_repo.get(adhoc_id)
                if adhoc_sess and adhoc_sess.status != SessionStatus.CLOSED:
                    if adhoc_sess.status == SessionStatus.ARCHIVED:
                        await sess_repo.activate(adhoc_sess.id, now=datetime.now(timezone.utc))
                        await session.commit()
                    return adhoc_sess.id, False

            # If no active ad-hoc session exists:
            selected_target = await tg_repo.get_target(update.chat_id, update.user_id)
            if not selected_target:
                return None, False

            now = datetime.now(timezone.utc)
            scope = SessionScope(type=ScopeType.TARGET, target_id=selected_target)
            new_sess = await sess_repo.create_adhoc(
                actor_id=str(update.user_id),
                scope=scope,
                now=now,
                source=ActorSource.TELEGRAM,
                display_name=update.username or f"telegram:{update.user_id}",
            )
            await tg_repo.set_adhoc_session(update.chat_id, update.user_id, new_sess.id)
            await session.commit()
            return new_sess.id, False

    async def _handle_command(self, update: TelegramChatUpdateModel, command: str) -> None:
        if command in {"/reset", "/new"}:
            async with self.session_factory() as session:
                tg_repo = TelegramChatRepository(session)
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
                await tg_repo.set_adhoc_session(update.chat_id, update.user_id, new_sess.id)
                await session.commit()

            if command == "/new":
                text = "Đã khởi tạo phiên hội thoại mới."
            else:
                text = _RESET_MESSAGE
        elif command == "/help":
            text = _HELP_MESSAGE
        elif command == "/targets":
            targets = await self.target_resolver.list_targets()
            lines = [f"- {t.application_id} ({t.namespace}) [{t.observed_state}]" for t in targets]
            text = (
                "Các target vận hành khả dụng:\n"
                + ("\n".join(lines) if lines else "(chưa có target nào)")
                + "\n\nSử dụng lệnh /target <id> để chọn mục tiêu vận hành."
            )
        elif command == "/target" or command.startswith("/target"):
            parts = (update.text or "").strip().split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                text = "Vui lòng chỉ định target. Ví dụ: /target hotel-reservation"
            else:
                target_id = parts[1].strip()
                try:
                    await self.target_resolver.resolve(target_id)
                    async with self.session_factory() as session:
                        tg_repo = TelegramChatRepository(session)
                        await tg_repo.set_target(update.chat_id, update.user_id, target_id)

                        sess_repo = SessionRepository(session)
                        now = datetime.now(timezone.utc)
                        scope = SessionScope(type=ScopeType.TARGET, target_id=target_id)
                        new_sess = await sess_repo.create_adhoc(
                            actor_id=str(update.user_id),
                            scope=scope,
                            now=now,
                            source=ActorSource.TELEGRAM,
                            display_name=update.username or f"telegram:{update.user_id}",
                        )
                        await tg_repo.set_adhoc_session(update.chat_id, update.user_id, new_sess.id)
                        await session.commit()
                    text = f"Đã chọn target vận hành: {target_id}"
                except Exception:
                    text = f"Target '{target_id}' không hợp lệ hoặc không tìm thấy."
        else:
            text = _START_MESSAGE

        self._require_receipt(await self.telegram_client.send_message(str(update.chat_id), text))
        async with self.session_factory() as session:
            await TelegramChatRepository(session).mark_completed(update.update_id)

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
            async with self.session_factory() as session:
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
                await session.commit()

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
        async with self.session_factory() as session:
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
            await session.commit()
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
        async with self.session_factory() as session:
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

    async def run_loop(self, poll_interval_seconds: float | None = None) -> None:
        interval = poll_interval_seconds or settings.TELEGRAM_CHAT_POLL_INTERVAL_SECONDS
        await self.recover_stale_claims()
        logger.info("Starting Telegram chat worker polling loop")
        while True:
            try:
                processed = await self.process_next()
                if processed is None:
                    await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Telegram chat worker polling pass failed")
                await asyncio.sleep(interval)
