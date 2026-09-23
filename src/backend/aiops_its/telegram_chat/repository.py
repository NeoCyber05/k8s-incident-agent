"""Persistence operations for Telegram webhook ingestion and workers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, desc, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from aiops_its.agent.chat.schemas import ChatHistoryMessage
from aiops_its.telegram_chat.persistence import (
    TelegramChatMessageModel,
    TelegramChatTargetModel,
    TelegramChatUpdateModel,
    TelegramToolMessageModel,
)
from aiops_its.telegram_chat.schemas import TelegramInboundMessage, TelegramUpdateState


class TelegramChatRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def enqueue(self, message: TelegramInboundMessage) -> bool:
        if await self.session.get(TelegramChatUpdateModel, message.update_id) is not None:
            return False
        self.session.add(
            TelegramChatUpdateModel(
                update_id=message.update_id,
                message_id=message.message_id,
                chat_id=message.chat_id,
                user_id=message.user_id,
                username=message.username,
                text=message.text,
                reply_to_message_id=message.reply_to_message_id,
                callback_query_id=message.callback_query_id,
                callback_data=message.callback_data,
            )
        )
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            return False
        return True

    async def claim_next(self) -> TelegramChatUpdateModel | None:
        now = datetime.now(timezone.utc)
        active = aliased(TelegramChatUpdateModel)
        statement = (
            select(TelegramChatUpdateModel)
            .where(
                TelegramChatUpdateModel.state.in_(
                    (TelegramUpdateState.QUEUED.value, TelegramUpdateState.RETRYING.value)
                ),
                TelegramChatUpdateModel.available_at <= now,
                ~exists().where(
                    active.state == TelegramUpdateState.PROCESSING.value,
                    active.chat_id == TelegramChatUpdateModel.chat_id,
                    active.user_id == TelegramChatUpdateModel.user_id,
                ),
            )
            .order_by(TelegramChatUpdateModel.update_id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(statement)
        model = result.scalar_one_or_none()
        if model is None:
            return None
        claimed = await self.session.execute(
            update(TelegramChatUpdateModel)
            .where(
                TelegramChatUpdateModel.update_id == model.update_id,
                TelegramChatUpdateModel.state.in_(
                    (TelegramUpdateState.QUEUED.value, TelegramUpdateState.RETRYING.value)
                ),
            )
            .values(
                state=TelegramUpdateState.PROCESSING.value,
                claimed_at=now,
                attempts=TelegramChatUpdateModel.attempts + 1,
            )
        )
        if claimed.rowcount != 1:
            await self.session.rollback()
            return None
        model.state = TelegramUpdateState.PROCESSING.value
        model.claimed_at = now
        await self.session.commit()
        return model

    async def recover_stale_claims(self, lease_seconds: int = 300) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
        result = await self.session.execute(
            update(TelegramChatUpdateModel)
            .where(
                TelegramChatUpdateModel.state == TelegramUpdateState.PROCESSING.value,
                or_(
                    TelegramChatUpdateModel.claimed_at.is_(None),
                    TelegramChatUpdateModel.claimed_at < cutoff,
                ),
            )
            .values(state=TelegramUpdateState.QUEUED.value, claimed_at=None)
        )
        await self.session.commit()
        return result.rowcount or 0

    async def add_history_message(
        self,
        *,
        chat_id: int,
        user_id: int,
        role: str,
        content: str,
        source_update_id: int | None = None,
        run_id: str | None = None,
    ) -> TelegramChatMessageModel:
        if source_update_id is not None:
            existing = await self.session.scalar(
                select(TelegramChatMessageModel).where(
                    TelegramChatMessageModel.source_update_id == source_update_id,
                    TelegramChatMessageModel.role == role,
                )
            )
            if existing is not None:
                return existing
        model = TelegramChatMessageModel(
            chat_id=chat_id,
            user_id=user_id,
            role=role,
            content=content,
            source_update_id=source_update_id,
            run_id=run_id,
        )
        self.session.add(model)
        await self.session.flush()
        return model

    async def get_history(
        self,
        chat_id: int,
        user_id: int,
        *,
        limit: int = 20,
        exclude_update_id: int | None = None,
    ) -> list[ChatHistoryMessage]:
        statement = select(TelegramChatMessageModel).where(
                TelegramChatMessageModel.chat_id == chat_id,
                TelegramChatMessageModel.user_id == user_id,
            )
        if exclude_update_id is not None:
            statement = statement.where(
                or_(
                    TelegramChatMessageModel.source_update_id.is_(None),
                    TelegramChatMessageModel.source_update_id != exclude_update_id,
                )
            )
        result = await self.session.execute(
            statement.order_by(
                desc(TelegramChatMessageModel.created_at), desc(TelegramChatMessageModel.id)
            )
            .limit(limit)
        )
        rows = list(reversed(result.scalars().all()))
        return [ChatHistoryMessage(role=row.role, content=row.content) for row in rows]

    async def reset_history(self, chat_id: int, user_id: int) -> int:
        result = await self.session.execute(
            delete(TelegramChatMessageModel).where(
                TelegramChatMessageModel.chat_id == chat_id,
                TelegramChatMessageModel.user_id == user_id,
            )
        )
        await self.session.commit()
        return result.rowcount or 0

    async def save_tool_message(self, update_id: int, tool_call_id: str, telegram_message_id: str) -> None:
        self.session.add(
            TelegramToolMessageModel(
                update_id=update_id,
                tool_call_id=tool_call_id,
                telegram_message_id=telegram_message_id,
            )
        )
        await self.session.commit()

    async def get_tool_message(self, update_id: int, tool_call_id: str) -> str | None:
        result = await self.session.execute(
            select(TelegramToolMessageModel.telegram_message_id).where(
                TelegramToolMessageModel.update_id == update_id,
                TelegramToolMessageModel.tool_call_id == tool_call_id,
            )
        )
        return result.scalar_one_or_none()

    async def mark_completed(self, update_id: int, *, run_id: str | None = None) -> None:
        await self.session.execute(
            update(TelegramChatUpdateModel)
            .where(TelegramChatUpdateModel.update_id == update_id)
            .values(
                state=TelegramUpdateState.COMPLETED.value,
                completed_at=datetime.now(timezone.utc),
                claimed_at=None,
                run_id=run_id,
                last_error_code=None,
            )
        )
        await self.session.commit()

    async def mark_retrying(
        self,
        update_id: int,
        *,
        error_code: str,
        delay_seconds: float,
    ) -> None:
        await self.session.execute(
            update(TelegramChatUpdateModel)
            .where(TelegramChatUpdateModel.update_id == update_id)
            .values(
                state=TelegramUpdateState.RETRYING.value,
                available_at=datetime.now(timezone.utc) + timedelta(seconds=delay_seconds),
                claimed_at=None,
                last_error_code=error_code,
            )
        )
        await self.session.commit()

    async def mark_failed(self, update_id: int, *, error_code: str) -> None:
        await self.session.execute(
            update(TelegramChatUpdateModel)
            .where(TelegramChatUpdateModel.update_id == update_id)
            .values(
                state=TelegramUpdateState.FAILED.value,
                completed_at=datetime.now(timezone.utc),
                claimed_at=None,
                last_error_code=error_code,
            )
        )
        await self.session.commit()

    async def get_target(self, chat_id: int, user_id: int) -> str | None:
        result = await self.session.execute(
            select(TelegramChatTargetModel.target_id).where(
                TelegramChatTargetModel.chat_id == chat_id,
                TelegramChatTargetModel.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def set_target(self, chat_id: int, user_id: int, target_id: str) -> None:
        target = await self.session.get(TelegramChatTargetModel, (chat_id, user_id))
        if target is None:
            self.session.add(
                TelegramChatTargetModel(
                    chat_id=chat_id,
                    user_id=user_id,
                    target_id=target_id,
                )
            )
        else:
            target.target_id = target_id
            target.updated_at = datetime.now(timezone.utc)
        await self.session.commit()

    async def get_adhoc_session(self, chat_id: int, user_id: int) -> str | None:
        result = await self.session.execute(
            select(TelegramChatTargetModel.adhoc_session_id).where(
                TelegramChatTargetModel.chat_id == chat_id,
                TelegramChatTargetModel.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def set_adhoc_session(self, chat_id: int, user_id: int, adhoc_session_id: str) -> None:
        target = await self.session.get(TelegramChatTargetModel, (chat_id, user_id))
        if target is None:
            self.session.add(
                TelegramChatTargetModel(
                    chat_id=chat_id,
                    user_id=user_id,
                    target_id="",
                    adhoc_session_id=adhoc_session_id,
                )
            )
        else:
            target.adhoc_session_id = adhoc_session_id
            target.updated_at = datetime.now(timezone.utc)
        await self.session.commit()

    async def get_max_update_id(self) -> int | None:
        statement = select(func.max(TelegramChatUpdateModel.update_id))
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()
