"""Durable integration operation worker."""

from __future__ import annotations

import asyncio

from aiops_its.integrations.repository import ProviderOperationRepository
from aiops_its.integrations.worker import ProviderOperationWorker
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.providers.contracts import ProviderError, ProviderErrorCode

logger = get_logger("aiops_its.integration_worker")


class IntegrationWorker:
    def __init__(self, session_factory=None) -> None:
        self.session_factory = session_factory or get_session_factory()

    async def run_once(self) -> bool:
        async with self.session_factory() as session:
            repository = ProviderOperationRepository(session)

            async def execute(operation):
                raise ProviderError(
                    provider_id=operation.provider_id or "provider-runner",
                    code=ProviderErrorCode.UNAVAILABLE,
                    message="provider runner executor is not configured",
                    retryable=True,
                )

            return await ProviderOperationWorker(repository, execute).run_once()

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


async def main() -> None:
    await IntegrationWorker().run_loop()


if __name__ == "__main__":
    asyncio.run(main())
