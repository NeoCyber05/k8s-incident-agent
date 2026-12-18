"""BSON / MongoDB Document mappers for Smart Monitor State & Snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from k8s_incident_agent.detection.smart.models import (
    AlarmPhase,
    AlarmState,
    DataStatus,
    EvaluationResult,
    SeriesKey,
)

if TYPE_CHECKING:
    from k8s_incident_agent.detection.smart.repository import MonitorIdentity


def ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def serialize_key(key: SeriesKey) -> dict[str, Any]:
    return {
        "source_id": key.source_id,
        "segment": key.segment,
        "environment": key.environment,
        "application_id": key.application_id,
        "metric": key.metric,
        "entity_id": key.entity_id,
        "labels": [list(pair) for pair in key.labels],
    }


def deserialize_key(payload: dict[str, Any]) -> SeriesKey:
    return SeriesKey(
        source_id=payload["source_id"],
        segment=payload["segment"],
        environment=payload["environment"],
        application_id=payload["application_id"],
        metric=payload["metric"],
        entity_id=payload["entity_id"],
        labels=tuple(tuple(pair) for pair in payload.get("labels", [])),
    )


def serialize_result(result: EvaluationResult) -> dict[str, Any]:
    return {
        "key": serialize_key(result.key),
        "monitor_id": result.monitor_id,
        "config_version": result.config_version,
        "model_version": result.model_version,
        "evaluated_at": result.evaluated_at,
        "data_status": result.data_status.value,
        "anomalous": result.anomalous,
        "reason": result.reason,
        "details": dict(result.details),
    }


def deserialize_result(payload: dict[str, Any]) -> EvaluationResult:
    key = deserialize_key(payload["key"])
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


def state_doc_to_alarm_state(doc: dict[str, Any]) -> Optional[AlarmState]:
    phase = doc.get("phase")
    if phase is None:
        return None
    try:
        alarm_phase = AlarmPhase(phase)
    except ValueError:
        alarm_phase = AlarmPhase(str(phase).lower())

    return AlarmState(
        key=SeriesKey(
            source_id=doc["source_id"],
            segment=doc["segment"],
            environment=doc["environment"],
            application_id=doc["application_id"],
            metric=doc.get("metric") or "unknown",
            entity_id=doc["entity_id"],
            labels=tuple(tuple(pair) for pair in (doc.get("labels") or ())),
        ),
        monitor_id=doc["monitor_id"],
        phase=alarm_phase,
        anomalous_streak=int(doc.get("anomalous_streak", 0)),
        normal_streak=int(doc.get("normal_streak", 0)),
        last_evaluated_at=doc["last_evaluated_at"] if doc.get("last_evaluated_at") is not None else float("-inf"),
        phase_changed_at=doc["phase_changed_at"] if doc.get("phase_changed_at") is not None else float("-inf"),
        revision=int(doc.get("revision", 0)),
        mode=doc.get("mode") or "shadow",
        config_version=doc.get("config_version") or "",
        last_observation_id=doc.get("last_observation_id"),
        disposed=bool(doc.get("disposed", False)),
    )


def new_smart_monitor_state_document(
    key: MonitorIdentity,
    *,
    worker_id: str,
    claim_token: str,
    lease_expires_at: datetime,
    now: datetime,
    state_id: str | None = None,
) -> dict[str, Any]:
    sid = state_id or uuid.uuid4().hex
    now_utc = ensure_utc(now) or datetime.now(timezone.utc)
    return {
        "_id": sid,
        "source_id": key.source_id,
        "segment": key.segment,
        "environment": key.environment,
        "application_id": key.application_id,
        "monitor_id": key.monitor_id,
        "entity_id": key.entity_id,
        "metric": None,
        "labels": [],
        "config_version": None,
        "model_version": None,
        "mode": None,
        "phase": None,
        "anomalous_streak": 0,
        "normal_streak": 0,
        "last_evaluated_at": None,
        "phase_changed_at": None,
        "revision": 0,
        "last_observation_id": None,
        "disposed": False,
        "last_result": None,
        "next_due_at": None,
        "claim_token": claim_token,
        "claimed_by": worker_id,
        "lease_expires_at": ensure_utc(lease_expires_at),
        "latest_evidence_snapshot_id": None,
        "latest_evidence_evaluated_at": None,
        "next_snapshot_sequence": 1,
        "disposed_at": None,
        "created_at": now_utc,
        "updated_at": now_utc,
    }


def new_smart_monitor_snapshot_document(
    state_id: str,
    sequence: int,
    kind: str,
    phase: str,
    evaluated_at: float,
    result: EvaluationResult,
    now: datetime,
    snapshot_id: str | None = None,
) -> dict[str, Any]:
    sid = snapshot_id or uuid.uuid4().hex
    now_utc = ensure_utc(now) or datetime.now(timezone.utc)
    return {
        "_id": sid,
        "state_id": state_id,
        "sequence": sequence,
        "kind": kind,
        "phase": phase,
        "evaluated_at": evaluated_at,
        "result": serialize_result(result),
        "created_at": now_utc,
    }
