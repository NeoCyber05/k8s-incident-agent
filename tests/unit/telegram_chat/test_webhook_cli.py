from __future__ import annotations

from types import SimpleNamespace

import pytest

from k8s_incident_agent.apps.telegram_webhook import execute
from k8s_incident_agent.telegram_chat.commands import TELEGRAM_COMMANDS


class FakeTelegramClient:
    def __init__(self):
        self.calls = []

    async def set_webhook(self, url: str, secret_token: str):
        self.calls.append(("setup", url, secret_token))
        return {"configured": True}

    async def set_my_commands(self, commands, *, scope, language_code=None):
        self.calls.append(("set_my_commands", commands, scope, language_code))
        return {"ok": True}

    async def set_chat_menu_button(self, chat_id, *, menu_button):
        self.calls.append(("set_chat_menu_button", chat_id, menu_button))
        return {"ok": True}

    async def get_webhook_info(self):
        self.calls.append(("info",))
        return {"url": "https://ops.example/api/v1/telegram/webhook"}

    async def delete_webhook(self):
        self.calls.append(("delete",))
        return {"deleted": True}


def config(
    url="https://ops.example/api/v1/telegram/webhook",
    secret="Secret_token-01",
    allowed_chat_ids=frozenset({2001, 2002}),
):
    return SimpleNamespace(
        TELEGRAM_WEBHOOK_URL=url,
        TELEGRAM_WEBHOOK_SECRET=secret,
        telegram_allowed_chat_ids=allowed_chat_ids,
    )


@pytest.mark.asyncio
async def test_setup_uses_configured_https_url_and_secret():
    client = FakeTelegramClient()
    result = await execute("setup", client=client, config=config())
    assert result == {
        "webhook": {"configured": True},
        "command_scopes_configured": 2,
        "menu_buttons_configured": 2,
    }
    assert client.calls == [
        ("setup", "https://ops.example/api/v1/telegram/webhook", "Secret_token-01"),
        ("set_my_commands", list(TELEGRAM_COMMANDS), {"type": "chat", "chat_id": 2001}, None),
        ("set_my_commands", list(TELEGRAM_COMMANDS), {"type": "chat", "chat_id": 2001}, "vi"),
        ("set_chat_menu_button", 2001, {"type": "commands"}),
        ("set_my_commands", list(TELEGRAM_COMMANDS), {"type": "chat", "chat_id": 2002}, None),
        ("set_my_commands", list(TELEGRAM_COMMANDS), {"type": "chat", "chat_id": 2002}, "vi"),
        ("set_chat_menu_button", 2002, {"type": "commands"}),
    ]


@pytest.mark.asyncio
async def test_setup_skips_private_chat_menu_api_for_group_chat_ids():
    client = FakeTelegramClient()

    result = await execute(
        "setup",
        client=client,
        config=config(allowed_chat_ids=frozenset({-1002002, 2001})),
    )

    assert result["command_scopes_configured"] == 2
    assert result["menu_buttons_configured"] == 1
    assert ("set_chat_menu_button", 2001, {"type": "commands"}) in client.calls
    assert not any(call[0] == "set_chat_menu_button" and call[1] == -1002002 for call in client.calls)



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
