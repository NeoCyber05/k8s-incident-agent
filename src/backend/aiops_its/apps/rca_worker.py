import asyncio
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.alerts.events import AlertRaisedV1
from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.consumer import RcaConsumer
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceCollector
from aiops_its.rca.providers import LiteLlmProvider, LlmProvider
from aiops_its.rca.repository import DEFAULT_CLAIM_LEASE_SECONDS, RcaRepository
from aiops_its.rca.service import RcaService

logger = get_logger("aiops_its.rca_worker")


class RcaWorker:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        evidence_collector: Optional[EvidenceCollector] = None,
        llm_provider: Optional[LlmProvider] = None,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.consumer = RcaConsumer(session_factory=self.session_factory)
        self.service = RcaService(
            session_factory=self.session_factory,
            evidence_collector=evidence_collector,
            llm_provider=llm_provider,
        )
        self._claims_recovered = False

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        async with self.session_factory() as session:
            recovered = await RcaRepository(session).recover_stale_claims(lease_seconds)
        self._claims_recovered = True
        if recovered:
            logger.info(f"Requeued {recovered} stale RCA claims")
        return recovered

    async def process_alert_envelope(self, envelope: EventEnvelope[AlertRaisedV1] | EventEnvelope[dict]) -> None:
        """Compatibility adapter for historical outbox/inbox deliveries."""
        claimed = await self.consumer.handle_envelope(envelope)
        if not claimed:
            return

        # Extract alert_id
        if isinstance(envelope.data, dict):
            alert_id = envelope.data.get("alert_id")
        else:
            alert_id = envelope.data.alert_id

        if not alert_id:
            return

        async with self.session_factory() as session:
            rca_repo = RcaRepository(session)
            run = await rca_repo.get_latest_run_for_alert(alert_id)
            if not run:
                logger.error(f"Could not find run for alert {alert_id}")
                return
        await self.process_queued_run(run.id)

    async def process_next(self) -> Optional[RcaRun]:
        """Claim and process the oldest queued RCA run."""
        if not self._claims_recovered:
            await self.recover_stale_claims()

        async with self.session_factory() as session:
            run = await RcaRepository(session).claim_next_queued()

        if run is None:
            return None

        return await self.process_queued_run(run)

    async def process_queued_run(self, run_id: str | RcaRun) -> Optional[RcaRun]:
        """Claim and process one specific queued run.

        A run object returned by a claim is accepted as well, which keeps this
        method useful for callers that separate claiming from processing.
        """
        if isinstance(run_id, RcaRun):
            run = run_id
            if run.state == RcaState.QUEUED:
                async with self.session_factory() as session:
                    run = await RcaRepository(session).claim_queued_run(run.id)
        else:
            async with self.session_factory() as session:
                run = await RcaRepository(session).claim_queued_run(run_id)

        if run is None:
            return None

        logger.info(f"Starting RCA analysis for run {run.id}")
        return await self.service.analyze_run(run.id)

    async def run_loop(self, poll_interval_seconds: float = 1.0) -> None:
        logger.info("Starting RCA worker polling loop")
        await self.recover_stale_claims()
        while True:
            try:
                processed = await self.process_next()
                if processed is None:
                    await asyncio.sleep(poll_interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as ex:
                logger.exception(f"RCA worker polling pass failed: {ex}")
                await asyncio.sleep(poll_interval_seconds)


async def main():
    worker = RcaWorker()
    await worker.run_loop()


if __name__ == "__main__":
    asyncio.run(main())
