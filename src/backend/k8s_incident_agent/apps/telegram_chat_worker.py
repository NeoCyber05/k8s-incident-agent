"""Process entry point for durable two-way Telegram chat and action-card delivery."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import prometheus_client
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.notifications.telegram import TelegramClient
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.metrics import AIOPS_REGISTRY
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from k8s_incident_agent.telegram_chat.action_worker import TelegramActionCardWorker
from k8s_incident_agent.telegram_chat.worker import TelegramChatWorker

logger = logging.getLogger(__name__)


def start_metrics_server(port: int) -> None:
    """Start standalone Prometheus metrics server with duplicate-start guard."""
    try:
        prometheus_client.start_http_server(port, registry=AIOPS_REGISTRY)
        logger.info(f"Prometheus metrics server started on port {port}")
    except Exception as ex:  # noqa: BLE001
        logger.warning(f"Failed to start Prometheus metrics server on port {port}: {ex}")


async def main(db: Optional[AsyncDatabase] = None) -> None:
    mongo_db = db if db is not None else get_mongo_database()
    telegram = TelegramClient()
    start_metrics_server(settings.TELEGRAM_WORKER_METRICS_PORT)
    await asyncio.gather(
        TelegramChatWorker(mongo_db, telegram_client=telegram).run_loop(),
        TelegramActionCardWorker(mongo_db, telegram_client=telegram).run_loop(),
    )


if __name__ == "__main__":
    asyncio.run(main())
