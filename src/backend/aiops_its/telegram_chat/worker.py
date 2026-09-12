"""Durable worker that runs Telegram messages through the shared chat graph."""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.agent.chat.schemas import ChatRequest
from aiops_its.agent.chat.service import ChatRunService
from aiops_its.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.telegram_chat.delivery import TelegramDeliveryError, TelegramTimelineDelivery
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import TelegramUpdateState

logger = get_logger("aiops_its.telegram_chat.worker")

_START_MESSAGE = (
    "Trợ lý vận hành VietOps\n"
    "Bạn có thể yêu cầu kiểm tra metrics, logs, cảnh báo, runbook hoặc các phiên mô phỏng. "
    "Trợ lý chỉ sử dụng công cụ đọc dữ liệu."
)
_HELP_MESSAGE = (
    "Lệnh hỗ trợ\n"
    "/start — giới thiệu khả năng\n"
    "/help — hiển thị hướng dẫn\n"
    "/reset — làm mới ngữ cảnh hội thoại"
)
_RESET_MESSAGE = "Ngữ cảnh hội thoại của bạn đã được làm mới."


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
        telegram_client: TelegramClient | Any | None = None,
        max_attempts: int | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.chat_service = chat_service or ChatRunService(session_factory=session_factory)
        self.telegram_client = telegram_client or TelegramClient()
        self.max_attempts = max_attempts or settings.TELEGRAM_CHAT_MAX_ATTEMPTS
        self._claims_recovered = False

    async def recover_stale_claims(self, lease_seconds: int = 300) -> int:
        async with self.session_factory() as session:
            recovered = await TelegramChatRepository(session).recover_stale_claims(lease_seconds)
        self._claims_recovered = True
        return recovered

    async def process_next(self):
        if not self._claims_recovered:
            await self.recover_stale_claims()
        async with self.session_factory() as session:
            update = await TelegramChatRepository(session).claim_next()
        if update is None:
            return None

        try:
            command = update.text.casefold().split(maxsplit=1)[0]
            if command in {"/start", "/help", "/reset"}:
                await self._handle_command(update, command)
                update.state = TelegramUpdateState.COMPLETED.value
                return update

            await self._run_graph(update)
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
        except Exception:
            logger.exception("Telegram chat run failed", extra={"update_id": update.update_id})
            await self._record_failure(
                update,
                error_code="CHAT_RUN_FAILED",
                retriable=True,
                retry_after=None,
            )
            return update

    async def _handle_command(self, update, command: str) -> None:
        if command == "/reset":
            async with self.session_factory() as session:
                await TelegramChatRepository(session).reset_history(update.chat_id, update.user_id)
            text = _RESET_MESSAGE
        elif command == "/help":
            text = _HELP_MESSAGE
        else:
            text = _START_MESSAGE
        self._require_receipt(await self.telegram_client.send_message(str(update.chat_id), text))
        async with self.session_factory() as session:
            await TelegramChatRepository(session).mark_completed(update.update_id)

    async def _run_graph(self, update) -> None:
        async with self.session_factory() as session:
            repository = TelegramChatRepository(session)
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
                content=update.text,
                source_update_id=update.update_id,
            )
            await session.commit()

        delivery = TelegramTimelineDelivery(
            self.telegram_client,
            _ToolMessageStore(self.session_factory),
            chat_id=update.chat_id,
            update_id=update.update_id,
        )
        run_id: str | None = None
        failed = False
        async for event in self.chat_service.events(ChatRequest(message=update.text, history=history)):
            run_id = str(event.run_id)
            await delivery.consume(event)
            failed = failed or event.type == "error"
        await delivery.flush()
        if failed:
            raise RuntimeError("chat graph emitted an error event")

        async with self.session_factory() as session:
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
        update,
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
