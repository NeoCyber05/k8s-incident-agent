from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.apps.api import create_app
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
from aiops_its.telegram_chat.persistence import TelegramChatUpdateModel


@pytest.fixture
async def app_and_factory(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "TELEGRAM_WEBHOOK_SECRET", "telegram-secret_123")
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", "2001")
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_USER_IDS", "3001")
    yield create_app(factory), factory
    await engine.dispose()


def update_payload(*, update_id: int = 501, chat_id: int = 2001, user_id: int = 3001) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 41,
            "from": {"id": user_id, "username": "operator", "is_bot": False},
            "chat": {"id": chat_id, "type": "private"},
            "text": "Kiểm tra hệ thống",
        },
    }


def test_webhook_rejects_missing_or_wrong_secret(app_and_factory):
    app, _ = app_and_factory
    with TestClient(app) as client:
        assert client.post("/api/v1/telegram/webhook", json=update_payload()).status_code == 401
        response = client.post(
            "/api/v1/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            json=update_payload(),
        )
    assert response.status_code == 401


def test_webhook_acknowledges_disallowed_and_unsupported_updates(app_and_factory, monkeypatch):
    app, _ = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    with TestClient(app) as client:
        disallowed = client.post(
            "/api/v1/telegram/webhook", headers=headers, json=update_payload(user_id=9999)
        )
        edited = client.post(
            "/api/v1/telegram/webhook",
            headers=headers,
            json={"update_id": 502, "edited_message": update_payload()["message"]},
        )
        monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", "")
        denied_by_default = client.post(
            "/api/v1/telegram/webhook", headers=headers, json=update_payload(update_id=503)
        )

    assert disallowed.json() == {"ok": True, "accepted": False}
    assert edited.json() == {"ok": True, "accepted": False}
    assert denied_by_default.json() == {"ok": True, "accepted": False}


@pytest.mark.asyncio
async def test_webhook_enqueues_text_once_and_acknowledges_duplicate(app_and_factory):
    app, factory = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    with TestClient(app) as client:
        first = client.post("/api/v1/telegram/webhook", headers=headers, json=update_payload())
        duplicate = client.post("/api/v1/telegram/webhook", headers=headers, json=update_payload())

    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(TelegramChatUpdateModel))

    assert first.json() == {"ok": True, "accepted": True}
    assert duplicate.json() == {"ok": True, "accepted": False}
    assert count == 1


@pytest.mark.asyncio
async def test_webhook_enqueues_reply_to_message_id(app_and_factory):
    app, factory = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    payload = update_payload(update_id=505)
    payload["message"]["reply_to_message"] = {"message_id": 99}

    with TestClient(app) as client:
        res = client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert res.status_code == 200
    assert res.json() == {"ok": True, "accepted": True}

    async with factory() as session:
        stored = await session.get(TelegramChatUpdateModel, 505)
    assert stored is not None
    assert stored.reply_to_message_id == 99


@pytest.mark.asyncio
async def test_webhook_enqueues_callback_query(app_and_factory):
    from datetime import datetime, timezone
    from aiops_its.chat_sessions.domain import BindingKind
    from aiops_its.chat_sessions.repository import SessionRepository

    app, factory = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    session_id = "12345678-1234-5678-1234-567812345678"

    async with factory() as session:
        await SessionRepository(session).add_binding(
            session_id=session_id,
            chat_id="2001",
            message_id="88",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id=None,
            now=datetime.now(timezone.utc),
        )
        await session.commit()

    payload = {
        "update_id": 506,
        "callback_query": {
            "id": "cb_query_999",
            "from": {"id": 3001, "username": "operator", "is_bot": False},
            "message": {
                "message_id": 88,
                "chat": {"id": 2001, "type": "private"},
            },
            "data": f"discuss:{session_id}",
        },
    }

    with TestClient(app) as client:
        res = client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert res.status_code == 200
    assert res.json() == {"ok": True, "accepted": True}

    async with factory() as session:
        stored = await session.get(TelegramChatUpdateModel, 506)
    assert stored is not None
    assert stored.callback_query_id == "cb_query_999"
    assert stored.callback_data == "discuss:12345678-1234-5678-1234-567812345678"
    assert stored.chat_id == 2001
    assert stored.user_id == 3001
