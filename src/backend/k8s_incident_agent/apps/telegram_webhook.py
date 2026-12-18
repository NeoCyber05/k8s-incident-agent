"""Explicit lifecycle CLI for the Telegram HTTPS webhook."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from typing import Any, Sequence
from urllib.parse import urlparse

from k8s_incident_agent.notifications.telegram import TelegramClient
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.telegram_chat.commands import TELEGRAM_COMMANDS

_SECRET_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


async def execute(
    action: str,
    *,
    client: TelegramClient | Any | None = None,
    config: Any = settings,
) -> dict[str, Any]:
    telegram = client or TelegramClient()
    if action == "setup":
        url = config.TELEGRAM_WEBHOOK_URL
        secret = config.TELEGRAM_WEBHOOK_SECRET
        parsed = urlparse(url or "")
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("TELEGRAM_WEBHOOK_URL must be a public HTTPS URL")
        if not _SECRET_PATTERN.fullmatch(secret or ""):
            raise ValueError(
                "TELEGRAM_WEBHOOK_SECRET must contain 1-256 letters, digits, underscores, or hyphens"
            )
        webhook_result = await telegram.set_webhook(url, secret)
        allowed_chat_ids = getattr(config, "telegram_allowed_chat_ids", frozenset())
        menu_buttons_configured = 0
        for chat_id in sorted(allowed_chat_ids):
            scope = {"type": "chat", "chat_id": chat_id}
            await telegram.set_my_commands(
                list(TELEGRAM_COMMANDS),
                scope=scope,
                language_code=None,
            )
            await telegram.set_my_commands(
                list(TELEGRAM_COMMANDS),
                scope=scope,
                language_code="vi",
            )
            if chat_id > 0:
                await telegram.set_chat_menu_button(
                    chat_id,
                    menu_button={"type": "commands"},
                )
                menu_buttons_configured += 1
        return {
            "webhook": webhook_result,
            "command_scopes_configured": len(allowed_chat_ids),
            "menu_buttons_configured": menu_buttons_configured,
        }
    if action == "info":
        return await telegram.get_webhook_info()
    if action == "delete":
        return await telegram.delete_webhook()
    raise ValueError(f"Unsupported action: {action}")



def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage the K8s Incident Agent Telegram webhook")
    parser.add_argument("action", choices=("setup", "info", "delete"))
    return parser


async def _async_main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    result = await execute(arguments.action)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return asyncio.run(_async_main(argv))
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
