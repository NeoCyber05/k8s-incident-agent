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
