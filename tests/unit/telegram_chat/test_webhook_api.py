from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.platform_kernel.config import settings


@pytest.fixture
async def app_and_factory(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_WEBHOOK_SECRET", "telegram-secret_123")
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", "2001")
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_USER_IDS", "3001")
    yield create_app(db=mongo_db), mongo_db


async def _stored_update(db, update_id: int) -> SimpleNamespace | None:
    doc = await db.telegram_chat_updates.find_one({"_id": update_id})
    return SimpleNamespace(**doc) if doc is not None else None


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


async def test_webhook_rejects_missing_or_wrong_secret(app_and_factory):
    app, _ = app_and_factory
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/v1/telegram/webhook", json=update_payload())).status_code == 401
        response = await client.post(
            "/api/v1/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            json=update_payload(),
        )
    assert response.status_code == 401


async def test_webhook_acknowledges_disallowed_and_unsupported_updates(app_and_factory, monkeypatch):
    app, _ = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        disallowed = await client.post(
            "/api/v1/telegram/webhook", headers=headers, json=update_payload(user_id=9999)
        )
        edited = await client.post(
            "/api/v1/telegram/webhook",
            headers=headers,
            json={"update_id": 502, "edited_message": update_payload()["message"]},
        )
        monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", "")
        denied_by_default = await client.post(
            "/api/v1/telegram/webhook", headers=headers, json=update_payload(update_id=503)
        )

    assert disallowed.json() == {"ok": True, "accepted": False}
    assert edited.json() == {"ok": True, "accepted": False}
    assert denied_by_default.json() == {"ok": True, "accepted": False}


async def test_webhook_enqueues_text_once_and_acknowledges_duplicate(app_and_factory):
    app, db = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post("/api/v1/telegram/webhook", headers=headers, json=update_payload())
        duplicate = await client.post("/api/v1/telegram/webhook", headers=headers, json=update_payload())

    count = await db.telegram_chat_updates.count_documents({})

    assert first.json() == {"ok": True, "accepted": True}
    assert duplicate.json() == {"ok": True, "accepted": False}
    assert count == 1


async def test_webhook_enqueues_reply_to_message_id(app_and_factory):
    app, db = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    payload = update_payload(update_id=505)
    payload["message"]["reply_to_message"] = {"message_id": 99}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert res.status_code == 200
    assert res.json() == {"ok": True, "accepted": True}

    stored = await _stored_update(db, 505)
    assert stored is not None
    assert stored.reply_to_message_id == 99


async def test_webhook_enqueues_callback_query(app_and_factory):
    from datetime import datetime, timezone
    from k8s_incident_agent.chat_sessions.domain import BindingKind
    from k8s_incident_agent.chat_sessions.repository import SessionRepository

    app, db = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    session_id = "12345678-1234-5678-1234-567812345678"

    await SessionRepository(db).add_binding(
        session_id=session_id,
        chat_id="2001",
        message_id="88",
        kind=BindingKind.ALERT_NOTIFICATION,
        notification_thread_id=None,
        now=datetime.now(timezone.utc),
    )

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

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert res.status_code == 200
    assert res.json() == {"ok": True, "accepted": True}

    stored = await _stored_update(db, 506)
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


async def test_webhook_enqueues_well_formed_action_callback_without_loading_action(app_and_factory):
    app, db = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    payload = callback_payload(update_id=601, data="ac:AbCdEfGhIjKlMnOpQrStUv")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "accepted": True}

    stored = await _stored_update(db, 601)
    assert stored is not None
    assert stored.callback_data == "ac:AbCdEfGhIjKlMnOpQrStUv"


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
    app, db = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    update_id = 700 + abs(hash(callback_data)) % 1000
    payload = callback_payload(update_id=update_id, data=callback_data)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "accepted": True}

    stored = await _stored_update(db, update_id)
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
async def test_webhook_rejects_malformed_and_oversized_callbacks(app_and_factory, bad_callback):
    app, _ = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}
    payload = callback_payload(update_id=801, data=bad_callback)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/v1/telegram/webhook", headers=headers, json=payload)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "accepted": False}


async def test_webhook_rejects_action_callback_for_disallowed_chat_or_user(app_and_factory):
    app, _ = app_and_factory
    headers = {"X-Telegram-Bot-Api-Secret-Token": "telegram-secret_123"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        disallowed_user = await client.post(
            "/api/v1/telegram/webhook",
            headers=headers,
            json=callback_payload(user_id=9999, data="ac:AbCdEfGhIjKlMnOpQrStUv"),
        )
        disallowed_chat = await client.post(
            "/api/v1/telegram/webhook",
            headers=headers,
            json=callback_payload(chat_id=9999, data="ac:AbCdEfGhIjKlMnOpQrStUv"),
        )

    assert disallowed_user.json() == {"ok": True, "accepted": False}
    assert disallowed_chat.json() == {"ok": True, "accepted": False}
