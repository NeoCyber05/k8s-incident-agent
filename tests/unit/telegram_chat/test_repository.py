from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.platform_kernel.database import Base
from aiops_its.telegram_chat.persistence import TelegramChatUpdateModel
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import TelegramInboundMessage, TelegramUpdateState


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


def inbound(update_id: int, *, text: str = "Kiểm tra hệ thống") -> TelegramInboundMessage:
    return TelegramInboundMessage(
        update_id=update_id,
        message_id=update_id + 100,
        chat_id=2001,
        user_id=3001,
        text=text,
        username="operator",
    )


@pytest.mark.asyncio
async def test_enqueue_is_idempotent_and_claims_oldest_update(session_factory):
    async with session_factory() as session:
        repository = TelegramChatRepository(session)
        assert await repository.enqueue(inbound(12)) is True
        assert await repository.enqueue(inbound(12)) is False
        assert await repository.enqueue(inbound(11)) is True

    async with session_factory() as session:
        claimed = await TelegramChatRepository(session).claim_next()

    assert claimed is not None
    assert claimed.update_id == 11
    assert claimed.state == TelegramUpdateState.PROCESSING.value
    assert claimed.attempts == 1


@pytest.mark.asyncio
async def test_history_returns_latest_twenty_messages_in_chronological_order(session_factory):
    async with session_factory() as session:
        repository = TelegramChatRepository(session)
        for index in range(25):
            await repository.add_history_message(
                chat_id=2001,
                user_id=3001,
                role="user" if index % 2 == 0 else "assistant",
                content=f"message-{index:02d}",
            )
        await session.commit()

    async with session_factory() as session:
        history = await TelegramChatRepository(session).get_history(2001, 3001, limit=20)

    assert len(history) == 20
    assert history[0].content == "message-05"
    assert history[-1].content == "message-24"


@pytest.mark.asyncio
async def test_reset_history_only_removes_selected_conversation(session_factory):
    async with session_factory() as session:
        repository = TelegramChatRepository(session)
        await repository.add_history_message(chat_id=2001, user_id=3001, role="user", content="remove")
        await repository.add_history_message(chat_id=2001, user_id=9999, role="user", content="keep")
        await session.commit()
        assert await repository.reset_history(2001, 3001) == 1

    async with session_factory() as session:
        repository = TelegramChatRepository(session)
        assert await repository.get_history(2001, 3001) == []
        retained = await repository.get_history(2001, 9999)
        assert [item.content for item in retained] == ["keep"]


@pytest.mark.asyncio
async def test_recover_stale_claim_returns_update_to_queue(session_factory):
    async with session_factory() as session:
        repository = TelegramChatRepository(session)
        await repository.enqueue(inbound(21))
        update = await session.get(TelegramChatUpdateModel, 21)
        assert update is not None
        update.state = TelegramUpdateState.PROCESSING.value
        update.claimed_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        await session.commit()

    async with session_factory() as session:
        recovered = await TelegramChatRepository(session).recover_stale_claims(lease_seconds=60)
        update = await session.get(TelegramChatUpdateModel, 21)

    assert recovered == 1
    assert update is not None
    assert update.state == TelegramUpdateState.QUEUED.value
    assert update.claimed_at is None
