"""PostgreSQL-friendly polling repository for durable lab runs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.lab.models import LabRun, LabRunModel, LabRunState, TERMINAL_STATES


ACTIVE_STATES = tuple(state.value for state in LabRunState if state not in TERMINAL_STATES)
DEFAULT_CLAIM_LEASE_SECONDS = 120


class ActiveLabRunConflictError(RuntimeError):
    pass


class LabRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, run: LabRun) -> None:
        conflict = await self.session.scalar(
            select(LabRunModel.id).where(
                LabRunModel.telemetry_source == run.telemetry_source,
                LabRunModel.application_id == run.application_id,
                LabRunModel.namespace == run.namespace,
                LabRunModel.state.in_(ACTIVE_STATES),
            ).limit(1)
        )
        if conflict is not None:
            raise ActiveLabRunConflictError(
                f"an active run already owns application namespace {run.namespace!r}"
            )
        self.session.add(LabRunModel.from_domain(run))
        await self.session.commit()

    async def list_active(self) -> list[LabRun]:
        models = (
            await self.session.execute(
                select(LabRunModel)
                .where(LabRunModel.state.in_(ACTIVE_STATES))
                .order_by(LabRunModel.created_at.desc())
            )
        ).scalars()
        return [model.to_domain() for model in models]

    async def get(self, run_id: str, *, for_update: bool = False) -> LabRun | None:
        statement = select(LabRunModel).where(LabRunModel.id == run_id)
        if for_update:
            statement = statement.with_for_update()
        model = (await self.session.execute(statement)).scalar_one_or_none()
        return model.to_domain() if model else None

    async def save(self, run: LabRun, *, release_claim: bool = True) -> None:
        model = await self.session.get(LabRunModel, run.id)
        if model is None:
            self.session.add(LabRunModel.from_domain(run))
        else:
            if release_claim:
                run.claimed_at = None
            model.update_from_domain(run)
        await self.session.commit()

    async def claim_next(self, lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS) -> LabRun | None:
        stale_before = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
        statement = (
            select(LabRunModel)
            .where(
                LabRunModel.state.in_(ACTIVE_STATES),
                or_(LabRunModel.claimed_at.is_(None), LabRunModel.claimed_at < stale_before),
            )
            .order_by(LabRunModel.created_at, LabRunModel.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        model = (await self.session.execute(statement)).scalar_one_or_none()
        if model is None:
            return None
        model.claimed_at = datetime.now(timezone.utc)
        await self.session.commit()
        return model.to_domain()

