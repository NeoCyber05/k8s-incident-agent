from datetime import datetime, timezone
from typing import List, Optional
import uuid
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from vietops.alerts.repository import AlertRepository
from vietops.notifications.domain import NotificationAttempt, NotificationChannel
from vietops.notifications.repository import NotificationRepository
from vietops.platform_kernel.database import get_session_factory
from vietops.platform_kernel.observability import get_logger
from vietops.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from vietops.rca.evidence import EvidenceCollector, sanitize_evidence_item
from vietops.rca.providers import LiteLlmProvider, LlmProvider
from vietops.rca.repository import RcaRepository
from vietops.rca.schemas import RcaAnalysisResult

logger = get_logger("vietops.rca.service")


class RcaService:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        evidence_collector: Optional[EvidenceCollector] = None,
        llm_provider: Optional[LlmProvider] = None,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.evidence_collector = evidence_collector or EvidenceCollector()
        self.llm_provider = llm_provider or LiteLlmProvider()

    async def analyze_run(self, run_id: str) -> RcaRun:
        """Collect and analyze one run without holding a DB transaction open."""
        async with self.session_factory() as session:
            rca_repo = RcaRepository(session)
            alert_repo = AlertRepository(session)

            run = await rca_repo.get_run_by_id(run_id)
            if not run:
                raise ValueError(f"RcaRun {run_id} not found")

            alert = await alert_repo.get_by_id(run.alert_id)
            if not alert:
                raise ValueError(f"Alert {run.alert_id} not found for RcaRun {run_id}")

            # A completed or terminal run is already fully processed. This is
            # important when an old envelope and the polling worker both see it.
            if run.state in (
                RcaState.COMPLETED,
                RcaState.FAILED,
                RcaState.INSUFFICIENT_DATA,
            ):
                return run

            if run.state == RcaState.QUEUED:
                run.transition_to(RcaState.COLLECTING_CONTEXT)
                run.claimed_at = datetime.now(timezone.utc)
                await rca_repo.save_run(run)
                await session.commit()

        # Provider calls happen outside the database transaction.
        bundle = await self.evidence_collector.collect(alert)
        for item in bundle.items:
            sanitize_evidence_item(item)

        async with self.session_factory() as session:
            rca_repo = RcaRepository(session)
            persisted_run = await rca_repo.get_run_by_id(run_id)
            if not persisted_run:
                raise ValueError(f"RcaRun {run_id} not found")

            if persisted_run.state in (
                RcaState.COMPLETED,
                RcaState.FAILED,
                RcaState.INSUFFICIENT_DATA,
            ):
                return persisted_run

            domain_evidences: List[EvidenceReference] = []
            for item in bundle.items:
                domain_evidences.append(
                    EvidenceReference(
                        id=item.id,
                        run_id=run_id,
                        type=item.type,
                        query_template_id=item.query_template_id,
                        parameters=item.parameters,
                        time_range=item.time_range,
                        checksum=item.checksum,
                        redacted_excerpt=item.redacted_excerpt,
                        freshness=item.freshness,
                        parsed=getattr(item, "parsed", []),
                        metadata=getattr(item, "metadata", {}),
                    )
                )

            evidence_id_mapping = await rca_repo.save_evidences(domain_evidences)
            persisted_run.evidences = domain_evidences

            if not bundle.items:
                logger.warning(f"No evidence collected for alert {alert.id}, setting INSUFFICIENT_DATA")
                persisted_run.transition_to(RcaState.INSUFFICIENT_DATA, error_code="NO_EVIDENCE_FOUND")
                await rca_repo.save_run(persisted_run)
                await session.commit()
                return persisted_run

            persisted_run.transition_to(RcaState.ANALYZING)
            await rca_repo.save_run(persisted_run)
            await session.commit()

        # Invoke the LLM with the existing two-attempt validation boundary.
        available_evidence_ids = {item.id for item in bundle.items}
        analysis_result: Optional[RcaAnalysisResult] = None
        last_error: Optional[str] = None

        for attempt in range(2):
            try:
                feedback = f"Error in previous attempt: {last_error}" if last_error else None
                analysis_result = await self.llm_provider.analyze(alert, bundle, feedback=feedback)

                invalid_cites = []
                for cause in analysis_result.root_causes:
                    for cite_id in cause.evidence_ids:
                        if cite_id not in available_evidence_ids:
                            invalid_cites.append(cite_id)

                if invalid_cites:
                    raise ValueError(
                        f"Unknown cited evidence IDs: {invalid_cites}. "
                        f"Allowed IDs: {list(available_evidence_ids)}"
                    )

                break
            except Exception as ex:
                logger.warning(f"LLM analysis attempt {attempt + 1} failed: {ex}")
                last_error = str(ex)
                analysis_result = None

        # Persist the report, terminal state and notification request together.
        async with self.session_factory() as session:
            rca_repo = RcaRepository(session)
            notif_repo = NotificationRepository(session)
            persisted_run = await rca_repo.get_run_by_id(run_id)
            if not persisted_run:
                raise ValueError(f"RcaRun {run_id} not found")

            if persisted_run.state in (
                RcaState.COMPLETED,
                RcaState.FAILED,
                RcaState.INSUFFICIENT_DATA,
            ):
                return persisted_run

            if analysis_result is not None:
                report = RcaReport(
                    id=str(uuid.uuid4()),
                    run_id=run_id,
                    summary=analysis_result.summary,
                    root_causes=[
                        {
                            **rc.model_dump(),
                            "evidence_ids": [
                                evidence_id_mapping.get(evidence_id, evidence_id)
                                for evidence_id in rc.evidence_ids
                            ],
                        }
                        for rc in analysis_result.root_causes
                    ],
                    suggested_actions=[sa.model_dump() for sa in analysis_result.suggested_actions],
                    missing_data=list(
                        dict.fromkeys(
                            [*analysis_result.missing_data, *bundle.unavailable_sources]
                        )
                    ),
                    overall_confidence=analysis_result.overall_confidence,
                    created_at=datetime.now(timezone.utc),
                )
                await rca_repo.save_report(report)
                persisted_run.report = report
                persisted_run.provider = getattr(self.llm_provider, "model", "llm-provider")
                persisted_run.model = getattr(self.llm_provider, "model", "llm-model")
                persisted_run.transition_to(RcaState.COMPLETED)
                await rca_repo.save_run(persisted_run)

                dedup_key = f"TELEGRAM:{alert.id}:{run_id}:v1"
                notification = await notif_repo.get_by_dedup_key(dedup_key)
                if notification is None:
                    notification = NotificationAttempt.create(
                        channel=NotificationChannel.TELEGRAM,
                        alert_id=alert.id,
                        run_id=run_id,
                        template_version="v1",
                    )
                    await notif_repo.save(notification)

            else:
                persisted_run.transition_to(
                    RcaState.FAILED,
                    error_code=(last_error or "LLM_ANALYSIS_FAILED")[:64],
                )
                await rca_repo.save_run(persisted_run)

            await session.commit()
            return persisted_run
