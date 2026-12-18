"""Polling worker process for approved action requests."""

from __future__ import annotations

import asyncio

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.actions.runner_client import ActionRunnerClient
from k8s_incident_agent.actions.worker import ActionWorker, ObservedChangeVerifier, RoutingVerifier
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.telegram_chat.action_integration import TelegramActionTransitionRecorder

logger = get_logger("k8s_incident_agent.action_worker")


def build_verifier() -> RoutingVerifier:
    return RoutingVerifier({}, default=ObservedChangeVerifier())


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
