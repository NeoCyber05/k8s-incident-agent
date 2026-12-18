"""Executable entrypoint for the Chat Session Maintenance Worker process."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.chat_sessions.worker import ChatSessionMaintenanceWorker
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.platform_kernel.mongo_wake import MongoWakeListener, QueueWatch
from k8s_incident_agent.platform_kernel.work_wake import WorkKind

logger = get_logger("k8s_incident_agent.apps.chat_session_worker")


async def main(db: AsyncDatabase | None = None) -> None:
    if db is None:
        db = get_mongo_database()

    wake_listener: MongoWakeListener | None = None
    with suppress(Exception):
        wake_listener = MongoWakeListener(
            db,
            watches=(
                QueueWatch(
                    collection_name="chat_sessions",
                    kind=WorkKind.CHAT_SESSION,
                ),
            ),
        )
        await wake_listener.start()

    worker = ChatSessionMaintenanceWorker(
        db=db,
        lease_seconds=settings.CHAT_SESSION_MAINTENANCE_LEASE_SECONDS,
        max_title_attempts=settings.CHAT_SESSION_TITLE_MAX_ATTEMPTS,
        title_retry_seconds=settings.CHAT_SESSION_TITLE_RETRY_SECONDS,
    )

    try:
        await worker.run_loop(
            poll_interval_seconds=settings.CHAT_SESSION_MAINTENANCE_POLL_INTERVAL_SECONDS,
            wake_listener=wake_listener,
        )
    finally:
        if wake_listener is not None:
            await wake_listener.close()


if __name__ == "__main__":
    asyncio.run(main())
