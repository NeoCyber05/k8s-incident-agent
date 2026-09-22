"""Process entry point for durable two-way Telegram chat and action-card delivery."""

from __future__ import annotations

import asyncio
import logging

import prometheus_client

from aiops_its.notifications.telegram import TelegramClient
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.metrics import AIOPS_REGISTRY
from aiops_its.telegram_chat.action_worker import TelegramActionCardWorker
from aiops_its.telegram_chat.worker import TelegramChatWorker

logger = logging.getLogger(__name__)


def start_metrics_server(port: int) -> None:
    """Start standalone Prometheus metrics server with duplicate-start guard."""
    try:
        prometheus_client.start_http_server(port, registry=AIOPS_REGISTRY)
        logger.info(f"Prometheus metrics server started on port {port}")
    except Exception as ex:  # noqa: BLE001
        logger.warning(f"Failed to start Prometheus metrics server on port {port}: {ex}")


async def main() -> None:
    factory = get_session_factory()
    telegram = TelegramClient()
    start_metrics_server(settings.TELEGRAM_WORKER_METRICS_PORT)
    await asyncio.gather(
        TelegramChatWorker(factory, telegram_client=telegram).run_loop(),
        TelegramActionCardWorker(factory, telegram_client=telegram).run_loop(),
    )


if __name__ == "__main__":
    asyncio.run(main())
