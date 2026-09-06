import hashlib
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from sqlalchemy import desc, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from aiops_its.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from aiops_its.rca.persistence import EvidenceReferenceModel, RcaReportModel, RcaRunModel
from aiops_its.rca.trace import trace_event_to_dict

DEFAULT_CLAIM_LEASE_SECONDS = 300


class RcaRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_run_by_id(self, run_id: str) -> Optional[RcaRun]:
        stmt = (
            select(RcaRunModel)
            .options(selectinload(RcaRunModel.evidences), selectinload(RcaRunModel.report))
            .where(RcaRunModel.id == run_id)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def get_by_id(self, run_id: str) -> Optional[RcaRun]:
        """Compatibility alias for repositories that use get_by_id."""
        return await self.get_run_by_id(run_id)

    async def get_latest_run_for_alert(self, alert_id: str) -> Optional[RcaRun]:
        stmt = (
            select(RcaRunModel)
            .options(selectinload(RcaRunModel.evidences), selectinload(RcaRunModel.report))
            .where(RcaRunModel.alert_id == alert_id)
            .order_by(desc(RcaRunModel.analysis_version))
            .limit(1)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def get_next_analysis_version(self, alert_id: str) -> int:
        stmt = select(func.max(RcaRunModel.analysis_version)).where(RcaRunModel.alert_id == alert_id)
        result = await self.session.execute(stmt)
        latest_version = result.scalar_one_or_none()
        return (latest_version or 0) + 1

    async def claim_next_queued(self) -> Optional[RcaRun]:
        """Claim and commit the oldest queued run.

        PostgreSQL uses SKIP LOCKED for concurrent workers. SQLite ignores the
        locking clause, so the conditional update also makes the claim
        idempotent for the SQLite test backend.
        """
        stmt = (
            select(RcaRunModel)
            .options(selectinload(RcaRunModel.evidences), selectinload(RcaRunModel.report))
            .where(RcaRunModel.state == RcaState.QUEUED.value)
            .order_by(RcaRunModel.started_at.asc(), RcaRunModel.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None

        claimed_at = datetime.now(timezone.utc)
        claimed = await self.session.execute(
            update(RcaRunModel)
            .where(
                RcaRunModel.id == model.id,
                RcaRunModel.state == RcaState.QUEUED.value,
            )
            .values(
                state=RcaState.COLLECTING_CONTEXT.value,
                claimed_at=claimed_at,
            )
        )
        if claimed.rowcount != 1:
            await self.session.rollback()
            return None

        model.state = RcaState.COLLECTING_CONTEXT.value
        model.claimed_at = claimed_at
        run = model.to_domain()
        await self.session.commit()
        return run

    async def claim_oldest_queued(self) -> Optional[RcaRun]:
        return await self.claim_next_queued()

    async def claim_next_queued_run(self) -> Optional[RcaRun]:
        return await self.claim_next_queued()

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        """Return abandoned in-flight RCA work to the queue."""
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
        result = await self.session.execute(
            update(RcaRunModel)
            .where(
                RcaRunModel.state.in_((
                    RcaState.COLLECTING_CONTEXT.value,
                    RcaState.ANALYZING.value,
                )),
                or_(
                    RcaRunModel.claimed_at.is_(None),
                    RcaRunModel.claimed_at < cutoff,
                ),
            )
            .values(
                state=RcaState.QUEUED.value,
                claimed_at=None,
            )
        )
        await self.session.commit()
        return result.rowcount or 0

    async def claim_queued_run(self, run_id: str) -> Optional[RcaRun]:
        """Claim a specific queued run for the legacy/manual worker adapter."""
        stmt = (
            select(RcaRunModel)
            .options(selectinload(RcaRunModel.evidences), selectinload(RcaRunModel.report))
            .where(
                RcaRunModel.id == run_id,
                RcaRunModel.state == RcaState.QUEUED.value,
            )
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None

        claimed_at = datetime.now(timezone.utc)
        claimed = await self.session.execute(
            update(RcaRunModel)
            .where(
                RcaRunModel.id == run_id,
                RcaRunModel.state == RcaState.QUEUED.value,
            )
            .values(
                state=RcaState.COLLECTING_CONTEXT.value,
                claimed_at=claimed_at,
            )
        )
        if claimed.rowcount != 1:
            await self.session.rollback()
            return None

        model.state = RcaState.COLLECTING_CONTEXT.value
        model.claimed_at = claimed_at
        run = model.to_domain()
        await self.session.commit()
        return run

    async def save_run(self, entity: RcaRun) -> None:
        existing = await self.session.get(RcaRunModel, entity.id)
        if existing:
            existing.state = entity.state.value
            existing.analysis_version = entity.analysis_version
            existing.claimed_at = entity.claimed_at
            existing.provider = entity.provider
            existing.model = entity.model
            existing.completed_at = entity.completed_at
            existing.error_code = entity.error_code
        else:
            model = RcaRunModel(
                id=entity.id,
                alert_id=entity.alert_id,
                analysis_version=entity.analysis_version,
                state=entity.state.value,
                provider=entity.provider,
                model=entity.model,
                started_at=entity.started_at,
                claimed_at=entity.claimed_at,
                completed_at=entity.completed_at,
                error_code=entity.error_code,
            )
            self.session.add(model)

    async def save_evidences(self, evidences: List[EvidenceReference]) -> Dict[str, str]:
        if not evidences:
            return {}

        evidence_ids = list({ev.id for ev in evidences})
        run_ids = list({ev.run_id for ev in evidences})
        existing_result = await self.session.execute(
            select(EvidenceReferenceModel).where(
                or_(
                    EvidenceReferenceModel.id.in_(evidence_ids),
                    EvidenceReferenceModel.run_id.in_(run_ids),
                )
            )
        )
        existing_by_id = {model.id: model for model in existing_result.scalars().all()}
        id_mapping: Dict[str, str] = {}

        for ev in evidences:
            source_id = ev.id
            existing = existing_by_id.get(source_id)
            if existing and existing.run_id == ev.run_id:
                existing.type = ev.type
                existing.query_template_id = ev.query_template_id
                existing.parameters = ev.parameters
                existing.time_range = ev.time_range
                existing.checksum = ev.checksum
                existing.redacted_excerpt = ev.redacted_excerpt
                existing.parsed = ev.parsed
                existing.profile_metadata = ev.metadata
                existing.freshness = ev.freshness
                id_mapping[source_id] = existing.id
                continue

            persisted_id = source_id
            if existing and existing.run_id != ev.run_id:
                # Collector IDs are stable across runs, while the legacy
                # schema has a globally unique evidence primary key.
                persisted_id = hashlib.sha256(
                    f"{ev.run_id}:{source_id}".encode("utf-8")
                ).hexdigest()
                existing = existing_by_id.get(persisted_id)
                if existing and existing.run_id == ev.run_id:
                    ev.id = persisted_id
                    existing.type = ev.type
                    existing.query_template_id = ev.query_template_id
                    existing.parameters = ev.parameters
                    existing.time_range = ev.time_range
                    existing.checksum = ev.checksum
                    existing.redacted_excerpt = ev.redacted_excerpt
                    existing.parsed = ev.parsed
                    existing.profile_metadata = ev.metadata
                    existing.freshness = ev.freshness
                    id_mapping[source_id] = persisted_id
                    continue

            ev.id = persisted_id
            id_mapping[source_id] = persisted_id
            model = EvidenceReferenceModel(
                id=persisted_id,
                run_id=ev.run_id,
                type=ev.type,
                query_template_id=ev.query_template_id,
                parameters=ev.parameters,
                time_range=ev.time_range,
                checksum=ev.checksum,
                redacted_excerpt=ev.redacted_excerpt,
                parsed=ev.parsed,
                profile_metadata=ev.metadata,
                freshness=ev.freshness,
            )
            self.session.add(model)
            existing_by_id[persisted_id] = model

        return id_mapping

    async def save_report(self, report: RcaReport) -> None:
        model = RcaReportModel(
            id=report.id,
            run_id=report.run_id,
            summary=report.summary,
            root_causes=report.root_causes,
            suggested_actions=report.suggested_actions,
            missing_data=report.missing_data,
            overall_confidence=report.overall_confidence,
            schema_version=report.schema_version,
            created_at=report.created_at,
            agent_thoughts=getattr(report, "agent_thoughts", []),
            tool_calls=getattr(report, "tool_calls", []),
            trace_events=[
                trace_event_to_dict(event)
                for event in getattr(report, "trace_events", [])
            ],
        )
        self.session.add(model)
