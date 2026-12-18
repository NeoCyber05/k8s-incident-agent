"""Transactional adapter over Task 6's pure lifecycle state machine (Task 7).

``SmartMonitorRepository`` is the durable-truth layer between the pure
in-memory state machine (``lifecycle.py``/``service.py``) and Task 8's
worker: the worker's tick loop is ``claim`` -> read -> (compute outside any
transaction) -> ``commit_evaluation``, repeated forever. Task 9/10 read
evidence back out via ``resolve_snapshot``/``EvidenceRef``.

Dual-mode: supports MongoDB (``AsyncDatabase``) as primary persistence and
SQLAlchemy (``AsyncSession``) as fallback for backward-compatible in-memory tests.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Union

from pymongo import ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from k8s_incident_agent.platform_kernel.mongo import commit_unit, rollback_unit
select = update = None
AsyncSession = Any
IntegrityError = Exception
from k8s_incident_agent.detection.smart.persistence import SmartMonitorSnapshotModel, SmartMonitorStateModel

from k8s_incident_agent.detection.smart.documents import (
    deserialize_result,
    ensure_utc,
    new_smart_monitor_snapshot_document,
    new_smart_monitor_state_document,
    serialize_result,
    state_doc_to_alarm_state,
)
from k8s_incident_agent.detection.smart.models import AlarmPhase, AlarmState, EvaluationResult, SeriesKey
from k8s_incident_agent.detection.smart.schema import (
    SMART_MONITOR_SNAPSHOTS_COLLECTION,
    SMART_MONITOR_STATE_COLLECTION,
)
from k8s_incident_agent.platform_kernel.mongo_transactions import run_transaction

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
    """The six-column identity a smart-monitor state row is keyed on."""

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
    from k8s_incident_agent.detection.smart.models import DataStatus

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

    def __init__(self, session_or_db: Union[AsyncSession, AsyncDatabase]):
        if isinstance(session_or_db, AsyncDatabase):
            self.db: Optional[AsyncDatabase] = session_or_db
            self.session: Optional[AsyncSession] = None
            self._state_col = self.db[SMART_MONITOR_STATE_COLLECTION]
            self._snap_col = self.db[SMART_MONITOR_SNAPSHOTS_COLLECTION]
        else:
            self.session = session_or_db
            self.db = None
            self._state_col = None
            self._snap_col = None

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
        if self.db is not None:
            return await self._claim_mongo(key, worker_id, now, lease_seconds)
        return await self._claim_sql(key, worker_id, now, lease_seconds)

    async def _claim_mongo(
        self,
        key: MonitorIdentity,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
    ) -> Optional[Claim]:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        lease_expires_at = now_utc + timedelta(seconds=lease_seconds)
        token = uuid.uuid4().hex

        identity_filter = {
            "source_id": key.source_id,
            "segment": key.segment,
            "environment": key.environment,
            "application_id": key.application_id,
            "monitor_id": key.monitor_id,
            "entity_id": key.entity_id,
        }

        doc = await self._state_col.find_one(identity_filter)
        if doc is None:
            state_id = uuid.uuid4().hex
            new_doc = new_smart_monitor_state_document(
                key,
                worker_id=worker_id,
                claim_token=token,
                lease_expires_at=lease_expires_at,
                now=now_utc,
                state_id=state_id,
            )
            try:
                await self._state_col.insert_one(new_doc)
            except DuplicateKeyError:
                doc = await self._state_col.find_one(identity_filter)
                if doc is None:
                    return None
            else:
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

        row_lease_expires_at = ensure_utc(doc.get("lease_expires_at"))
        available = doc.get("claim_token") is None or row_lease_expires_at is None or row_lease_expires_at <= now_utc
        if not available:
            return None

        claim_filter = {
            "_id": doc["_id"],
            "$or": [
                {"claim_token": None},
                {"lease_expires_at": None},
                {"lease_expires_at": {"$lte": now_utc}},
            ],
        }
        updated = await self._state_col.find_one_and_update(
            claim_filter,
            {
                "$set": {
                    "claim_token": token,
                    "claimed_by": worker_id,
                    "lease_expires_at": lease_expires_at,
                    "updated_at": now_utc,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            return None

        latest_ref = None
        if updated.get("latest_evidence_snapshot_id"):
            seq_doc = await self._snap_col.find_one(
                {"_id": updated["latest_evidence_snapshot_id"]},
                projection={"sequence": 1},
            )
            seq = seq_doc.get("sequence", 0) if seq_doc else 0
            latest_ref = EvidenceRef(state_id=updated["_id"], sequence=seq)

        return Claim(
            state_id=updated["_id"],
            identity=key,
            claim_token=token,
            lease_expires_at=lease_expires_at,
            state=state_doc_to_alarm_state(updated),
            latest_evidence_ref=latest_ref,
            latest_evidence_evaluated_at=updated.get("latest_evidence_evaluated_at"),
            next_sequence=int(updated.get("next_snapshot_sequence", 1)),
        )

    async def _claim_sql(
        self,
        key: MonitorIdentity,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
    ) -> Optional[Claim]:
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
                await rollback_unit(self.session)
                row = await self._get_row(key)
                if row is None:
                    return None
            else:
                await commit_unit(self.session)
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
            await rollback_unit(self.session)
            return None
        await commit_unit(self.session)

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
        session: AsyncClientSession | None = None,
    ) -> Optional[CommittedDecision]:
        if self.db is not None:
            return await self._commit_evaluation_mongo(
                claim, state, result, now, periodic_snapshot=periodic_snapshot, session=session
            )
        return await self._commit_evaluation_sql(
            claim, state, result, now, periodic_snapshot=periodic_snapshot
        )

    async def _commit_evaluation_mongo(
        self,
        claim: Claim,
        state: AlarmState,
        result: EvaluationResult,
        now: datetime,
        *,
        periodic_snapshot: bool = False,
        session: AsyncClientSession | None = None,
    ) -> Optional[CommittedDecision]:
        previous_phase = claim.state.phase if claim.state is not None else None
        is_transition = previous_phase != state.phase
        write_snapshot = is_transition or periodic_snapshot
        sequence = claim.next_sequence
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)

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
            "last_result": serialize_result(result),
            "updated_at": now_utc,
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
        }
        if state.disposed and not was_disposed:
            values["disposed_at"] = now_utc

        snapshot_doc = None
        if write_snapshot:
            snapshot_id = uuid.uuid4().hex
            snapshot_doc = new_smart_monitor_snapshot_document(
                state_id=claim.state_id,
                sequence=sequence,
                kind="transition" if is_transition else "diagnostic",
                phase=state.phase.value,
                evaluated_at=result.evaluated_at,
                result=result,
                now=now_utc,
                snapshot_id=snapshot_id,
            )
            evidence_ref = EvidenceRef(state_id=claim.state_id, sequence=sequence)
            latest_ref = evidence_ref
            latest_evaluated_at = result.evaluated_at
            values["latest_evidence_snapshot_id"] = snapshot_id
            values["latest_evidence_evaluated_at"] = result.evaluated_at
            values["next_snapshot_sequence"] = sequence + 1

        async def _apply_commit(sess: AsyncClientSession) -> bool:
            if snapshot_doc is not None:
                await self._snap_col.insert_one(snapshot_doc, session=sess)
            res = await self._state_col.update_one(
                {
                    "_id": claim.state_id,
                    "claim_token": claim.claim_token,
                    "lease_expires_at": {"$gt": now_utc},
                },
                {"$set": values},
                session=sess,
            )
            return res.modified_count == 1

        if session is not None:
            ok = await _apply_commit(session)
        else:
            try:
                ok = await run_transaction(self.db, _apply_commit)
            except Exception:
                ok = False

        if not ok:
            return None

        return CommittedDecision(
            identity=claim.identity,
            state=state,
            result=result,
            evidence_ref=evidence_ref,
            latest_evidence_ref=latest_ref,
            latest_evidence_evaluated_at=latest_evaluated_at,
        )

    async def _commit_evaluation_sql(
        self,
        claim: Claim,
        state: AlarmState,
        result: EvaluationResult,
        now: datetime,
        *,
        periodic_snapshot: bool = False,
    ) -> Optional[CommittedDecision]:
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
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
        }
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
                created_at=now,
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
            await rollback_unit(self.session)
            return None

        await commit_unit(self.session)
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
        if self.db is not None:
            return await self._load_exportable_mongo(now)
        return await self._load_exportable_sql(now)

    async def _load_exportable_mongo(self, now: datetime) -> tuple[CommittedDecision, ...]:
        cursor = self._state_col.find(
            {
                "phase": AlarmPhase.FIRING.value,
                "mode": "alert",
                "disposed": False,
            }
        )
        decisions: list[CommittedDecision] = []
        async for doc in cursor:
            alarm_state = state_doc_to_alarm_state(doc)
            if alarm_state is None or doc.get("last_result") is None:
                continue
            result = deserialize_result(doc["last_result"])
            latest_ref = None
            if doc.get("latest_evidence_snapshot_id"):
                snap = await self._snap_col.find_one(
                    {"_id": doc["latest_evidence_snapshot_id"]},
                    projection={"sequence": 1},
                )
                seq = snap.get("sequence", 0) if snap else 0
                latest_ref = EvidenceRef(state_id=doc["_id"], sequence=seq)
            identity = MonitorIdentity(
                source_id=doc["source_id"],
                segment=doc["segment"],
                environment=doc["environment"],
                application_id=doc["application_id"],
                monitor_id=doc["monitor_id"],
                entity_id=doc["entity_id"],
            )
            decisions.append(
                CommittedDecision(
                    identity=identity,
                    state=alarm_state,
                    result=result,
                    evidence_ref=None,
                    latest_evidence_ref=latest_ref,
                    latest_evidence_evaluated_at=doc.get("latest_evidence_evaluated_at"),
                )
            )
        return tuple(decisions)

    async def _load_exportable_sql(self, now: datetime) -> tuple[CommittedDecision, ...]:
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
        if self.db is not None:
            return await self._latest_evidence_ref_for_identity_mongo(identity)
        return await self._latest_evidence_ref_for_identity_sql(identity)

    async def _latest_evidence_ref_for_identity_mongo(self, identity: MonitorIdentity) -> Optional[EvidenceRef]:
        doc = await self._state_col.find_one(
            {
                "source_id": identity.source_id,
                "segment": identity.segment,
                "environment": identity.environment,
                "application_id": identity.application_id,
                "monitor_id": identity.monitor_id,
                "entity_id": identity.entity_id,
            },
            projection={"latest_evidence_snapshot_id": 1},
        )
        if doc is None or not doc.get("latest_evidence_snapshot_id"):
            return None
        snap = await self._snap_col.find_one(
            {"_id": doc["latest_evidence_snapshot_id"]},
            projection={"sequence": 1},
        )
        seq = snap.get("sequence", 0) if snap else 0
        return EvidenceRef(state_id=doc["_id"], sequence=seq)

    async def _latest_evidence_ref_for_identity_sql(self, identity: MonitorIdentity) -> Optional[EvidenceRef]:
        row = await self._get_row(identity)
        if row is None:
            return None
        return await self._latest_evidence_ref(row)

    async def current_state_for_identity(self, identity: MonitorIdentity) -> Optional[AlarmState]:
        if self.db is not None:
            return await self._current_state_for_identity_mongo(identity)
        return await self._current_state_for_identity_sql(identity)

    async def _current_state_for_identity_mongo(self, identity: MonitorIdentity) -> Optional[AlarmState]:
        doc = await self._state_col.find_one(
            {
                "source_id": identity.source_id,
                "segment": identity.segment,
                "environment": identity.environment,
                "application_id": identity.application_id,
                "monitor_id": identity.monitor_id,
                "entity_id": identity.entity_id,
            }
        )
        if doc is None:
            return None
        return state_doc_to_alarm_state(doc)

    async def _current_state_for_identity_sql(self, identity: MonitorIdentity) -> Optional[AlarmState]:
        row = await self._get_row(identity)
        if row is None:
            return None
        return _state_to_alarm_state(row)

    async def resolve_snapshot(self, ref: EvidenceRef) -> Optional[EvaluationResult]:
        if self.db is not None:
            return await self._resolve_snapshot_mongo(ref)
        return await self._resolve_snapshot_sql(ref)

    async def _resolve_snapshot_mongo(self, ref: EvidenceRef) -> Optional[EvaluationResult]:
        doc = await self._snap_col.find_one(
            {"state_id": ref.state_id, "sequence": ref.sequence}
        )
        if doc is None or "result" not in doc:
            return None
        return deserialize_result(doc["result"])

    async def _resolve_snapshot_sql(self, ref: EvidenceRef) -> Optional[EvaluationResult]:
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
        if self.db is not None:
            return await self._prune_mongo(
                now,
                diagnostic_retention_days=diagnostic_retention_days,
                closed_retention_days=closed_retention_days,
            )
        return await self._prune_sql(
            now,
            diagnostic_retention_days=diagnostic_retention_days,
            closed_retention_days=closed_retention_days,
        )

    async def _prune_mongo(
        self,
        now: datetime,
        *,
        diagnostic_retention_days: int,
        closed_retention_days: int,
    ) -> int:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        diagnostic_cutoff = now_utc - timedelta(days=diagnostic_retention_days)
        closed_cutoff = now_utc - timedelta(days=closed_retention_days)

        states = await self._state_col.find({}).to_list(length=None)
        total_deleted = 0
        for doc in states:
            protected_id = doc.get("latest_evidence_snapshot_id")
            if protected_id is not None:
                if not doc.get("disposed", False):
                    protect = True
                else:
                    disposal_time = ensure_utc(doc.get("disposed_at") or doc.get("updated_at"))
                    protect = disposal_time is not None and disposal_time > closed_cutoff
            else:
                protect = False

            snapshots = await self._snap_col.find({"state_id": doc["_id"]}).to_list(length=None)
            for snap in snapshots:
                if protect and snap["_id"] == protected_id:
                    continue
                created = ensure_utc(snap.get("created_at"))
                if created is None:
                    continue
                if snap.get("kind") == "diagnostic":
                    eligible = created < diagnostic_cutoff
                else:
                    if not doc.get("disposed", False):
                        eligible = False
                    else:
                        eligible = created < closed_cutoff
                if eligible:
                    await self._snap_col.delete_one({"_id": snap["_id"]})
                    total_deleted += 1

        return total_deleted

    async def _prune_sql(
        self,
        now: datetime,
        *,
        diagnostic_retention_days: int,
        closed_retention_days: int,
    ) -> int:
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

        await commit_unit(self.session)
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
    # internal helpers (SQL)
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
