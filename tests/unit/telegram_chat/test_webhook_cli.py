from __future__ import annotations

from types import SimpleNamespace

import pytest

from aiops_its.apps.telegram_webhook import execute


class FakeTelegramClient:
    def __init__(self):
        self.calls = []

    async def set_webhook(self, url: str, secret_token: str):
        self.calls.append(("setup", url, secret_token))
        return {"configured": True}

    async def get_webhook_info(self):
        self.calls.append(("info",))
        return {"url": "https://ops.example/api/v1/telegram/webhook"}

    async def delete_webhook(self):
        self.calls.append(("delete",))
        return {"deleted": True}


def config(url="https://ops.example/api/v1/telegram/webhook", secret="Secret_token-01"):
    return SimpleNamespace(TELEGRAM_WEBHOOK_URL=url, TELEGRAM_WEBHOOK_SECRET=secret)


@pytest.mark.asyncio
async def test_setup_uses_configured_https_url_and_secret():
    client = FakeTelegramClient()
    result = await execute("setup", client=client, config=config())
    assert result == {"configured": True}
    assert client.calls == [
        ("setup", "https://ops.example/api/v1/telegram/webhook", "Secret_token-01")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "secret"),
    [
        ("http://ops.example/hook", "Secret_token-01"),
        (None, "Secret_token-01"),
        ("https://ops.example/hook", "secret with spaces"),
        ("https://ops.example/hook", ""),
    ],
)
async def test_setup_rejects_unsafe_or_missing_configuration(url, secret):
    with pytest.raises(ValueError):
        await execute("setup", client=FakeTelegramClient(), config=config(url, secret))


@pytest.mark.asyncio
async def test_info_and_delete_delegate_without_setup_side_effects():
    client = FakeTelegramClient()
    assert "url" in await execute("info", client=client, config=config())
    assert await execute("delete", client=client, config=config()) == {"deleted": True}
    assert client.calls == [("info",), ("delete",)]
