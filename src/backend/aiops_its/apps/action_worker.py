"""Polling worker process for approved action requests."""

from __future__ import annotations

import asyncio

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.actions.executors.its import FIELD_ACTION_BY_NAME
from aiops_its.actions.runner_client import ActionRunnerClient
from aiops_its.actions.worker import ActionWorker, ObservedChangeVerifier, RoutingVerifier
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.mongo import get_mongo_database
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.telegram_chat.action_integration import TelegramActionTransitionRecorder

logger = get_logger("aiops_its.action_worker")


def build_verifier() -> RoutingVerifier:
    routes = {}
    if settings.ITS_MODULE_ENABLED:
        from aiops_its.its.verification import ItsRecoveryVerifier

        its = ItsRecoveryVerifier(
            settings.PROMETHEUS_URL,
            timeout_seconds=settings.ITS_ACTION_VERIFY_TIMEOUT_SECONDS,
            interval_seconds=settings.ITS_ACTION_VERIFY_INTERVAL_SECONDS,
        )
        routes = {name: its for name in FIELD_ACTION_BY_NAME}
    return RoutingVerifier(routes, default=ObservedChangeVerifier())


async def run_forever(poll_seconds: float = 1.0, db: AsyncDatabase | None = None) -> None:
    mongo_db = db if db is not None else get_mongo_database()
    worker = ActionWorker(
        runner=ActionRunnerClient(settings.ACTION_RUNNER_URL, settings.ACTION_RUNNER_TOKEN),
        transition_recorder=TelegramActionTransitionRecorder(),
        verifier=build_verifier(),
        db=mongo_db,
    )
    while True:
        try:
            await worker.run_once()
        except Exception:
            logger.exception("action worker iteration failed")
        await asyncio.sleep(poll_seconds)


def main() -> None:
    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
