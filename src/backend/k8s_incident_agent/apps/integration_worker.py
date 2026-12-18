"""Durable integration operation worker."""

from __future__ import annotations

import asyncio
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.integrations.repository import ProviderOperationRepository
from k8s_incident_agent.integrations.worker import ProviderOperationWorker
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database, open_db
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.providers.contracts import ProviderError, ProviderErrorCode

logger = get_logger("k8s_incident_agent.integration_worker")


class IntegrationWorker:
    def __init__(self, db: AsyncDatabase | None = None, session_factory: Any = None) -> None:
        if db is None and isinstance(session_factory, AsyncDatabase):
            db = session_factory
        if db is None and session_factory is None:
            db = get_mongo_database()
        self.db = db
        self.session_factory = session_factory

    async def _run_with_repo(self, repository: ProviderOperationRepository) -> bool:
        async def execute(operation):
            raise ProviderError(
                provider_id=operation.provider_id or "provider-runner",
                code=ProviderErrorCode.UNAVAILABLE,
                message="provider runner executor is not configured",
                retryable=True,
            )

        return await ProviderOperationWorker(repository, execute).run_once()

    async def run_once(self) -> bool:
        if self.db is not None:
            repository = ProviderOperationRepository(self.db)
            return await self._run_with_repo(repository)
        if self.session_factory is not None:
            async with open_db(self.session_factory) as session:
                repository = ProviderOperationRepository(session)
                return await self._run_with_repo(repository)
        raise RuntimeError("IntegrationWorker requires db or session_factory")

    async def run_loop(self, poll_interval_seconds: float = 1.0) -> None:
        while True:
            try:
                if not await self.run_once():
                    await asyncio.sleep(poll_interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("integration worker polling pass failed")
                await asyncio.sleep(poll_interval_seconds)


async def main(db: AsyncDatabase | None = None) -> None:
    await IntegrationWorker(db=db).run_loop()


if __name__ == "__main__":
    asyncio.run(main())
