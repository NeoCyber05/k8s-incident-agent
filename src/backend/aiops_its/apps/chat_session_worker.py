"""Executable entrypoint for the Chat Session Maintenance Worker process."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from aiops_its.chat_sessions.worker import ChatSessionMaintenanceWorker
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.platform_kernel.work_wake import PostgresWakeListener, database_url_to_asyncpg_dsn

logger = get_logger("aiops_its.apps.chat_session_worker")


async def main() -> None:
    session_factory = get_session_factory()
    wake_listener: PostgresWakeListener | None = None
    if settings.DATABASE_URL.startswith(("postgresql", "postgres")):
        with suppress(Exception):
            dsn = database_url_to_asyncpg_dsn(settings.DATABASE_URL)
            wake_listener = PostgresWakeListener(dsn)
            await wake_listener.start()

    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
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
