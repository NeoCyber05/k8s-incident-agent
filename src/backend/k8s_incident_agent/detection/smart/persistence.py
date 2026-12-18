"""Pure dataclass models for durable ITS smart-alerting state and evidence (SQL-free)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

__all__ = ["SmartMonitorStateModel", "SmartMonitorSnapshotModel"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class SmartMonitorStateModel:
    id: str
    source_id: str
    segment: str
    environment: str
    application_id: str
    monitor_id: str
    entity_id: str
    metric: Optional[str] = None
    labels: list[list[str]] = field(default_factory=list)
    config_version: Optional[str] = None
    model_version: Optional[str] = None
    mode: Optional[str] = None
    phase: Optional[str] = None
    anomalous_streak: int = 0
    normal_streak: int = 0
    last_evaluated_at: Optional[float] = None
    phase_changed_at: Optional[float] = None
    revision: int = 0
    last_observation_id: Optional[str] = None
    disposed: bool = False
    last_result: Optional[dict[str, Any]] = None
    next_due_at: Optional[datetime] = None
    claim_token: Optional[str] = None
    claimed_by: Optional[str] = None
    lease_expires_at: Optional[datetime] = None
    latest_evidence_snapshot_id: Optional[str] = None
    latest_evidence_evaluated_at: Optional[float] = None
    next_snapshot_sequence: int = 1
    disposed_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)
    snapshots: list["SmartMonitorSnapshotModel"] = field(default_factory=list)


@dataclass
class SmartMonitorSnapshotModel:
    id: str
    state_id: str
    sequence: int
    kind: str  # "transition" | "diagnostic"
    phase: str
    evaluated_at: float
    result: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=_utcnow)
    state: Optional[SmartMonitorStateModel] = None
