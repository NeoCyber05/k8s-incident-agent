"""Transactional adapter over Task 6's pure lifecycle state machine (Task 7).

``SmartMonitorRepository`` is the durable-truth layer between the pure
in-memory state machine (``lifecycle.py``/``service.py``) and Task 8's
worker: the worker's tick loop is ``claim`` -> read -> (compute outside any
transaction) -> ``commit_evaluation``, repeated forever. Task 9/10 read
evidence back out via ``resolve_snapshot``/``EvidenceRef``.

Nothing in this module calls into ``lifecycle.py``/``seasonal.py``/etc:
``state``/``result`` arrive already computed, and this module only persists
them, fenced by an optimistic claim token so a crashed/overlapping worker can
never publish a stale decision (see ``commit_evaluation``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.detection.smart.models import AlarmPhase, AlarmState, EvaluationResult, SeriesKey
from aiops_its.detection.smart.persistence import SmartMonitorSnapshotModel, SmartMonitorStateModel

__all__ = [
    "MonitorIdentity",
    "EvidenceRef",
    "Claim",
    "CommittedDecision",
    "SmartMonitorRepository",
    "DEFAULT_CLAIM_LEASE_SECONDS",
    "DEFAULT_DIAGNOSTIC_RETENTION_DAYS",
    "DEFAULT_CLOSED_RETENTION_DAYS",
]

DEFAULT_CLAIM_LEASE_SECONDS = 120
DEFAULT_DIAGNOSTIC_RETENTION_DAYS = 7
DEFAULT_CLOSED_RETENTION_DAYS = 30


@dataclass(frozen=True, slots=True)
class MonitorIdentity:
    """The six-column identity a smart-monitor state row is keyed on.

    Distinct from ``SeriesKey`` because ``SeriesKey`` carries ``metric`` and
    ``labels`` (series-shape identity) rather than ``monitor_id`` (which
    monitor produced the evaluation) -- a state row is keyed on *both* which
    series and which monitor.
    """

    source_id: str
    segment: str
    environment: str
    application_id: str
    monitor_id: str
    entity_id: str

    @classmethod
    def from_key(cls, key: SeriesKey, monitor_id: str) -> "MonitorIdentity":
        return cls(
            source_id=key.source_id,
            segment=key.segment,
            environment=key.environment,
            application_id=key.application_id,
            monitor_id=monitor_id,
            entity_id=key.entity_id,
        )


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """A stable, content-independent pointer to one snapshot row."""

    state_id: str
    sequence: int


@dataclass(frozen=True, slots=True)
class Claim:
    """Result of a successful ``claim``: a fenced lease on one identity's state row."""

    state_id: str
    identity: MonitorIdentity
    claim_token: str
    lease_expires_at: datetime
    state: Optional[AlarmState]
    latest_evidence_ref: Optional[EvidenceRef]
    latest_evidence_evaluated_at: Optional[float]
    next_sequence: int


@dataclass(frozen=True, slots=True)
class CommittedDecision:
    """Result of a successful ``commit_evaluation``."""

    identity: MonitorIdentity
    state: AlarmState
    result: EvaluationResult
    evidence_ref: Optional[EvidenceRef]
    latest_evidence_ref: Optional[EvidenceRef]
    latest_evidence_evaluated_at: Optional[float]


def _serialize_key(key: SeriesKey) -> dict[str, object]:
    return {
        "source_id": key.source_id,
        "segment": key.segment,
        "environment": key.environment,
        "application_id": key.application_id,
        "metric": key.metric,
        "entity_id": key.entity_id,
        "labels": [list(pair) for pair in key.labels],
    }


def _serialize_result(result: EvaluationResult) -> dict[str, object]:
    return {
        "key": _serialize_key(result.key),
        "monitor_id": result.monitor_id,
        "config_version": result.config_version,
        "model_version": result.model_version,
        "evaluated_at": result.evaluated_at,
        "data_status": result.data_status.value,
        "anomalous": result.anomalous,
        "reason": result.reason,
        "details": dict(result.details),
    }


def _deserialize_result(payload: dict[str, object]) -> EvaluationResult:
    from aiops_its.detection.smart.models import DataStatus

    key_payload = payload["key"]
    key = SeriesKey(
        source_id=key_payload["source_id"],
        segment=key_payload["segment"],
        environment=key_payload["environment"],
        application_id=key_payload["application_id"],
        metric=key_payload["metric"],
        entity_id=key_payload["entity_id"],
        labels=tuple(tuple(pair) for pair in key_payload.get("labels", [])),
    )
    return EvaluationResult(
        key=key,
        monitor_id=payload["monitor_id"],
        config_version=payload["config_version"],
        model_version=payload["model_version"],
        evaluated_at=payload["evaluated_at"],
        data_status=DataStatus(payload["data_status"]),
        anomalous=payload["anomalous"],
        reason=payload["reason"],
        details=payload.get("details", {}),
    )


def _ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite drops tzinfo on round-trip; normalize to UTC-aware everywhere."""

    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _state_to_alarm_state(row: SmartMonitorStateModel) -> Optional[AlarmState]:
    if row.phase is None:
        return None
    return AlarmState(
        key=SeriesKey(
            source_id=row.source_id,
            segment=row.segment,
            environment=row.environment,
            application_id=row.application_id,
            metric=row.metric or "unknown",
            entity_id=row.entity_id,
            labels=tuple(tuple(pair) for pair in (row.labels or ())),
        ),
        monitor_id=row.monitor_id,
        phase=AlarmPhase(row.phase),
        anomalous_streak=row.anomalous_streak,
        normal_streak=row.normal_streak,
        last_evaluated_at=row.last_evaluated_at if row.last_evaluated_at is not None else float("-inf"),
        phase_changed_at=row.phase_changed_at if row.phase_changed_at is not None else float("-inf"),
        revision=row.revision,
        mode=row.mode or "shadow",
        config_version=row.config_version or "",
        last_observation_id=row.last_observation_id,
        disposed=row.disposed,
    )


class SmartMonitorRepository:
    """Durable state/evidence store for ITS smart alerting (Task 7)."""

    def __init__(self, session: AsyncSession):
        self.session = session

    # ------------------------------------------------------------------
    # claim / commit
    # ------------------------------------------------------------------

    async def claim(
        self,
        key: MonitorIdentity,
        worker_id: str,
        now: datetime,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> Optional[Claim]:
        """Acquire a fenced lease on ``key``'s state row.

        Creates the row (unclaimed, no prior state) if it does not exist
        yet. Returns ``None`` if another worker currently holds a
        not-yet-expired lease on this identity.
        """

        lease_expires_at = now + timedelta(seconds=lease_seconds)
        token = uuid.uuid4().hex

        row = await self._get_row(key)
        if row is None:
            state_id = uuid.uuid4().hex
            row = SmartMonitorStateModel(
                id=state_id,
                source_id=key.source_id,
                segment=key.segment,
                environment=key.environment,
                application_id=key.application_id,
                monitor_id=key.monitor_id,
                entity_id=key.entity_id,
                claim_token=token,
                claimed_by=worker_id,
                lease_expires_at=lease_expires_at,
                next_snapshot_sequence=1,
            )
            self.session.add(row)
            try:
                await self.session.flush()
            except IntegrityError:
                await self.session.rollback()
                # Lost the insert race to another claimer; fall through to
                # the normal conditional-update path against their row.
                row = await self._get_row(key)
                if row is None:
                    return None
            else:
                await self.session.commit()
                return Claim(
                    state_id=state_id,
                    identity=key,
                    claim_token=token,
                    lease_expires_at=lease_expires_at,
                    state=None,
                    latest_evidence_ref=None,
                    latest_evidence_evaluated_at=None,
                    next_sequence=1,
                )

        row_lease_expires_at = _ensure_utc(row.lease_expires_at)
        available = row.claim_token is None or row_lease_expires_at is None or row_lease_expires_at <= now
        if not available:
            return None

        stmt = (
            update(SmartMonitorStateModel)
            .where(
                SmartMonitorStateModel.id == row.id,
                (SmartMonitorStateModel.claim_token.is_(None))
                | (SmartMonitorStateModel.lease_expires_at.is_(None))
                | (SmartMonitorStateModel.lease_expires_at <= now),
            )
            .values(claim_token=token, claimed_by=worker_id, lease_expires_at=lease_expires_at)
            .execution_options(synchronize_session=False)
        )
        result = await self.session.execute(stmt)
        if (result.rowcount or 0) != 1:
            await self.session.rollback()
            return None
        await self.session.commit()

        return Claim(
            state_id=row.id,
            identity=key,
            claim_token=token,
            lease_expires_at=lease_expires_at,
            state=_state_to_alarm_state(row),
            latest_evidence_ref=await self._latest_evidence_ref(row),
            latest_evidence_evaluated_at=row.latest_evidence_evaluated_at,
            next_sequence=row.next_snapshot_sequence,
        )

    async def commit_evaluation(
        self,
        claim: Claim,
        state: AlarmState,
        result: EvaluationResult,
        now: datetime,
        *,
        periodic_snapshot: bool = False,
    ) -> Optional[CommittedDecision]:
        """Durably publish ``state``/``result`` under ``claim``'s fenced lease.

        A snapshot row is written when either this commit is a lifecycle
        phase transition (detected here by comparing ``claim.state.phase`` to
        ``state.phase`` -- not wall-clock-based, so this is not the cadence
        inference the worker owns) or the caller passes
        ``periodic_snapshot=True`` (Task 8's ~5 minute diagnostic cadence).
        Both the state row and (if written) the snapshot row are committed
        together in one transaction, fenced by ``claim.claim_token`` so a
        lease that expired/was reclaimed since ``claim`` cannot publish.
        """

        previous_phase = claim.state.phase if claim.state is not None else None
        is_transition = previous_phase != state.phase

        write_snapshot = is_transition or periodic_snapshot
        sequence = claim.next_sequence
        evidence_ref: Optional[EvidenceRef] = None
        latest_ref = claim.latest_evidence_ref
        latest_evaluated_at = claim.latest_evidence_evaluated_at

        was_disposed = claim.state.disposed if claim.state is not None else False

        values: dict[str, object] = {
            "phase": state.phase.value,
            "anomalous_streak": state.anomalous_streak,
            "normal_streak": state.normal_streak,
            "last_evaluated_at": state.last_evaluated_at,
            "phase_changed_at": state.phase_changed_at,
            "revision": state.revision,
            "mode": state.mode,
            "config_version": state.config_version,
            "last_observation_id": state.last_observation_id,
            "disposed": state.disposed,
            "metric": result.key.metric,
            "labels": [list(pair) for pair in result.key.labels],
            "model_version": result.model_version,
            "last_result": _serialize_result(result),
            "updated_at": now,
            # Release the lease on successful commit: the worker's tick loop
            # is claim -> compute -> commit_evaluation, repeated every tick,
            # so the next tick must be able to claim again immediately
            # rather than waiting out this tick's lease.
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
        }
        # disposed_at is sticky: set exactly once, on the disposing commit;
        # never cleared or recomputed on later commits of an already
        # disposed row.
        if state.disposed and not was_disposed:
            values["disposed_at"] = now

        if write_snapshot:
            snapshot_id = uuid.uuid4().hex
            snapshot = SmartMonitorSnapshotModel(
                id=snapshot_id,
                state_id=claim.state_id,
                sequence=sequence,
                kind="transition" if is_transition else "diagnostic",
                phase=state.phase.value,
                evaluated_at=result.evaluated_at,
                result=_serialize_result(result),
            )
            self.session.add(snapshot)
            evidence_ref = EvidenceRef(state_id=claim.state_id, sequence=sequence)
            latest_ref = evidence_ref
            latest_evaluated_at = result.evaluated_at
            values["latest_evidence_snapshot_id"] = snapshot_id
            values["latest_evidence_evaluated_at"] = result.evaluated_at
            values["next_snapshot_sequence"] = sequence + 1

        stmt = (
            update(SmartMonitorStateModel)
            .where(
                SmartMonitorStateModel.id == claim.state_id,
                SmartMonitorStateModel.claim_token == claim.claim_token,
                SmartMonitorStateModel.lease_expires_at > now,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        outcome = await self.session.execute(stmt)
        if (outcome.rowcount or 0) != 1:
            await self.session.rollback()
            return None

        await self.session.commit()
        return CommittedDecision(
            identity=claim.identity,
            state=state,
            result=result,
            evidence_ref=evidence_ref,
            latest_evidence_ref=latest_ref,
            latest_evidence_evaluated_at=latest_evaluated_at,
        )

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------

    async def load_exportable(self, now: datetime) -> tuple[CommittedDecision, ...]:
        """All currently-actionable (FIRING + alert mode + not disposed) states.

        Only reads committed rows (ordinary SELECT against the session's
        transactional view); never reads a concurrently in-flight write from
        another, uncommitted transaction.
        """

        stmt = select(SmartMonitorStateModel).where(
            SmartMonitorStateModel.phase == AlarmPhase.FIRING.value,
            SmartMonitorStateModel.mode == "alert",
            SmartMonitorStateModel.disposed.is_(False),
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        decisions: list[CommittedDecision] = []
        for row in rows:
            alarm_state = _state_to_alarm_state(row)
            if alarm_state is None or row.last_result is None:
                continue
            result = _deserialize_result(row.last_result)
            latest_ref = (
                EvidenceRef(state_id=row.id, sequence=await self._sequence_for_snapshot(row.latest_evidence_snapshot_id))
                if row.latest_evidence_snapshot_id
                else None
            )
            identity = MonitorIdentity(
                source_id=row.source_id,
                segment=row.segment,
                environment=row.environment,
                application_id=row.application_id,
                monitor_id=row.monitor_id,
                entity_id=row.entity_id,
            )
            decisions.append(
                CommittedDecision(
                    identity=identity,
                    state=alarm_state,
                    result=result,
                    evidence_ref=None,
                    latest_evidence_ref=latest_ref,
                    latest_evidence_evaluated_at=row.latest_evidence_evaluated_at,
                )
            )
        return tuple(decisions)

    async def latest_evidence_ref_for_identity(self, identity: MonitorIdentity) -> Optional[EvidenceRef]:
        """Read-only lookup of the latest retained ``EvidenceRef`` for ``identity``.

        Unlike ``claim``, this never creates a row, never takes a lease, and
        never mutates anything -- it is Task 9's read path for RCA evidence
        (``aiops_its.detection.smart.evidence.SmartEvidenceAdapter``), which
        must be able to resolve evidence without competing with the
        worker's claim/commit cycle.
        """

        row = await self._get_row(identity)
        if row is None:
            return None
        return await self._latest_evidence_ref(row)

    async def current_state_for_identity(self, identity: MonitorIdentity) -> Optional[AlarmState]:
        """Read-only lookup of the current committed ``AlarmState`` for ``identity``.

        Never creates a row, never takes a lease -- Task 10's recovery gate
        reads a smart monitor's *own* durable state (phase/normal_streak)
        here rather than through any live-telemetry heuristic.
        """

        row = await self._get_row(identity)
        if row is None:
            return None
        return _state_to_alarm_state(row)

    async def resolve_snapshot(self, ref: EvidenceRef) -> Optional[EvaluationResult]:
        stmt = select(SmartMonitorSnapshotModel).where(
            SmartMonitorSnapshotModel.state_id == ref.state_id,
            SmartMonitorSnapshotModel.sequence == ref.sequence,
        )
        row = (await self.session.execute(stmt)).scalar_one_or_none()
        if row is None:
            return None
        return _deserialize_result(row.result)

    # ------------------------------------------------------------------
    # retention
    # ------------------------------------------------------------------

    async def prune(
        self,
        now: datetime,
        *,
        diagnostic_retention_days: int = DEFAULT_DIAGNOSTIC_RETENTION_DAYS,
        closed_retention_days: int = DEFAULT_CLOSED_RETENTION_DAYS,
    ) -> int:
        """Delete evidence snapshots past their retention window.

        Never deletes the row referenced by a state's
        ``latest_evidence_snapshot_id`` while that alarm is not yet
        disposed/archived. For a disposed alarm, that same "latest" row is
        still protected until ``closed_retention_days`` have passed since
        disposal. All other (non-latest) snapshot rows are eligible once
        older than ``diagnostic_retention_days`` -- except non-latest
        transition snapshots belonging to a still-live (not disposed) alarm,
        which are left alone entirely (no time-based policy for an active
        incident's historical transitions is specified; the conservative
        choice is to keep them).
        """

        diagnostic_cutoff = now - timedelta(days=diagnostic_retention_days)
        closed_cutoff = now - timedelta(days=closed_retention_days)

        states = (await self.session.execute(select(SmartMonitorStateModel))).scalars().all()
        total_deleted = 0
        for row in states:
            protected_id = row.latest_evidence_snapshot_id
            if protected_id is not None:
                if not row.disposed:
                    protect = True
                else:
                    disposal_time = _ensure_utc(row.disposed_at or row.updated_at)
                    protect = disposal_time is not None and disposal_time > closed_cutoff
            else:
                protect = False

            snap_stmt = select(SmartMonitorSnapshotModel).where(SmartMonitorSnapshotModel.state_id == row.id)
            snapshots = (await self.session.execute(snap_stmt)).scalars().all()
            for snap in snapshots:
                if protect and snap.id == protected_id:
                    continue
                if snap.kind == "diagnostic":
                    eligible = self._older_than(snap, diagnostic_cutoff)
                else:  # transition
                    if not row.disposed:
                        eligible = False
                    else:
                        eligible = self._older_than(snap, closed_cutoff)
                if eligible:
                    await self.session.delete(snap)
                    total_deleted += 1

        await self.session.commit()
        return total_deleted

    @staticmethod
    def _older_than(snapshot: SmartMonitorSnapshotModel, cutoff: datetime) -> bool:
        created = snapshot.created_at
        if created is None:
            return False
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return created < cutoff

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------

    async def _get_row(self, key: MonitorIdentity) -> Optional[SmartMonitorStateModel]:
        stmt = select(SmartMonitorStateModel).where(
            SmartMonitorStateModel.source_id == key.source_id,
            SmartMonitorStateModel.segment == key.segment,
            SmartMonitorStateModel.environment == key.environment,
            SmartMonitorStateModel.application_id == key.application_id,
            SmartMonitorStateModel.monitor_id == key.monitor_id,
            SmartMonitorStateModel.entity_id == key.entity_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def _sequence_for_snapshot(self, snapshot_id: Optional[str]) -> int:
        if snapshot_id is None:
            return 0
        stmt = select(SmartMonitorSnapshotModel.sequence).where(SmartMonitorSnapshotModel.id == snapshot_id)
        value = (await self.session.execute(stmt)).scalar_one_or_none()
        return value or 0

    async def _latest_evidence_ref(self, row: SmartMonitorStateModel) -> Optional[EvidenceRef]:
        if row.latest_evidence_snapshot_id is None:
            return None
        sequence = await self._sequence_for_snapshot(row.latest_evidence_snapshot_id)
        return EvidenceRef(state_id=row.id, sequence=sequence)

