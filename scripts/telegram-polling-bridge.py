"""Local development polling bridge for Telegram.

Polls updates from Telegram Bot API via getUpdates and forwards them to
http://localhost:8000/api/v1/telegram/webhook.
Allows testing Telegram Bot locally without requiring ngrok or a public HTTPS URL.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

# Add src/backend to sys.path
backend_path = Path(__file__).resolve().parent.parent / "src" / "backend"
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

import httpx
from k8s_incident_agent.notifications.telegram import TelegramClient
from k8s_incident_agent.platform_kernel.config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("telegram_polling_bridge")


async def main() -> None:
    client = TelegramClient()
    secret = settings.TELEGRAM_WEBHOOK_SECRET or "k8s-incident-agent-webhook-secret-local"
    webhook_url = "http://localhost:8000/api/v1/telegram/webhook"

    logger.info("Starting Telegram Polling Bridge for local development...")
    logger.info("Forwarding updates to: %s", webhook_url)
    logger.info("Allowed chats: %s", settings.telegram_allowed_chat_ids)
    logger.info("Allowed users: %s", settings.telegram_allowed_user_ids)

    # Ensure webhook is cleared on Telegram so getUpdates works
    try:
        await client.delete_webhook()
        logger.info("Cleared Telegram webhook to allow long polling.")
    except Exception as exc:
        logger.warning("Could not clear webhook: %s", exc)

    offset: int | None = None
    async with httpx.AsyncClient(timeout=15.0) as http:
        while True:
            try:
                updates = await client.get_updates(offset=offset, limit=100, timeout=10)
                for update in updates:
                    update_id = update.get("update_id")
                    if isinstance(update_id, int):
                        offset = update_id + 1

                    try:
                        resp = await http.post(
                            webhook_url,
                            json=update,
                            headers={"X-Telegram-Bot-Api-Secret-Token": secret},
                        )
                        logger.info(
                            "Forwarded update %s -> status %d (accepted=%s)",
                            update_id,
                            resp.status_code,
                            resp.json().get("accepted") if resp.status_code == 200 else False,
                        )
                    except Exception as err:
                        logger.error("Failed to forward update %s: %s", update_id, err)

            except asyncio.CancelledError:
                logger.info("Polling bridge stopped.")
                break
            except Exception as exc:
                logger.error("Polling error: %s", exc)
                await asyncio.sleep(2.0)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bridge terminated by user.")
