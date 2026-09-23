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


def callback_payload(
    *,
    update_id: int = 601,
    chat_id: int = 2001,
    user_id: int = 3001,
    data: str = "ac:AbCdEfGhIjKlMnOpQrStUv",
    message_id: int = 88,
) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb_query_{update_id}",
            "from": {"id": user_id, "username": "operator", "is_bot": False},
            "message": {
                "message_id": message_id,
                "chat": {"id": chat_id, "type": "private"},
            },
            "data": data,
        },
    }


@pytest.mark.asyncio
async def test_webhook_enqueues_well_formed_action_callback_without_loading_action(app_and_factory):
    app, factory = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    payload = callback_payload(update_id=601, data="ac:AbCdEfGhIjKlMnOpQrStUv")

    with TestClient(app) as client:
        response = client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "accepted": True}

    async with factory() as session:
        stored = await session.get(TelegramChatUpdateModel, 601)
    assert stored is not None
    assert stored.callback_data == "ac:AbCdEfGhIjKlMnOpQrStUv"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "callback_data",
    [
        "menu:targets",
        "menu:incidents",
        "menu:pending",
        "menu:new",
        "nav:target:0123456789abcdef",
        "nav:incident:12345678-1234-5678-1234-567812345678",
        "nav:action:12345678-1234-5678-1234-567812345678",
    ],
)
async def test_webhook_enqueues_menu_and_navigation_callbacks(app_and_factory, callback_data):
    app, factory = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    update_id = 700 + abs(hash(callback_data)) % 1000
    payload = callback_payload(update_id=update_id, data=callback_data)

    with TestClient(app) as client:
        response = client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "accepted": True}

    async with factory() as session:
        stored = await session.get(TelegramChatUpdateModel, update_id)
    assert stored is not None
    assert stored.callback_data == callback_data


@pytest.mark.parametrize(
    "bad_callback",
    [
        "ac:short",
        "ac:too_long_characters_12345678",
        "ac:invalid!chars@#$%",
        "menu:unknown",
        "menu:target",
        "nav:target:nothex123456789",
        "nav:target:0123",
        "nav:incident:not-a-uuid",
        "nav:incident:12345",
        "nav:action:not-a-uuid",
        "nav:unknown:12345678-1234-5678-1234-567812345678",
        "random_callback",
        "discuss:not-a-uuid",
        "a" * 65,
    ],
)
def test_webhook_rejects_malformed_and_oversized_callbacks(app_and_factory, bad_callback):
    app, _ = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    payload = callback_payload(update_id=801, data=bad_callback)

    with TestClient(app) as client:
        response = client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "accepted": False}


def test_webhook_rejects_action_callback_for_disallowed_chat_or_user(app_and_factory):
    app, _ = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}

    with TestClient(app) as client:
        disallowed_user = client.post(
            "/api/v1/telegram/webhook",
            headers=headers,
            json=callback_payload(user_id=9999, data="ac:AbCdEfGhIjKlMnOpQrStUv"),
        )
        disallowed_chat = client.post(
            "/api/v1/telegram/webhook",
            headers=headers,
            json=callback_payload(chat_id=9999, data="ac:AbCdEfGhIjKlMnOpQrStUv"),
        )

    assert disallowed_user.json() == {"ok": True, "accepted": False}
    assert disallowed_chat.json() == {"ok": True, "accepted": False}

