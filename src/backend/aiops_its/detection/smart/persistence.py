"""SQLAlchemy ORM models for durable ITS smart-alerting state and evidence.

Two tables (design doc section 8, Task 7):

- ``smart_monitor_state``: one row per (source_id, segment, environment,
  application_id, monitor_id, entity_id) identity -- the durable
  ``AlarmState`` plus lease/claim-fencing columns and a carried-forward
  "latest retained evidence" pointer.
- ``smart_monitor_snapshot``: an append-only evidence/diagnostic log,
  referencing its owning state row plus a per-state monotonic ``sequence``.

These are plain mapped classes; all state-machine logic lives in
``lifecycle.py`` (pure) and ``repository.py`` (the transactional adapter that
calls it). Nothing here performs I/O beyond what SQLAlchemy does for us.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from aiops_its.platform_kernel.database import Base

__all__ = ["SmartMonitorStateModel", "SmartMonitorSnapshotModel"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SmartMonitorStateModel(Base):
    """Durable state for one (monitor, series) pair.

    Identity is the six-column tuple from the design doc; ``id`` is a
    surrogate primary key so the snapshot table and lease columns have a
    stable short foreign key to point at.
    """

    __tablename__ = "smart_monitor_state"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "segment",
            "environment",
            "application_id",
            "monitor_id",
            "entity_id",
            name="uq_smart_monitor_state_identity",
        ),
        Index("ix_smart_monitor_state_lease", "lease_expires_at"),
        Index(
            "ix_smart_monitor_state_exportable",
            "phase",
            "mode",
            "disposed",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    # --- identity --------------------------------------------------------
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    segment: Mapped[str] = mapped_column(String(64), nullable=False)
    environment: Mapped[str] = mapped_column(String(64), nullable=False)
    application_id: Mapped[str] = mapped_column(String(128), nullable=False)
    monitor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    metric: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    labels: Mapped[list[list[str]]] = mapped_column(JSON, default=list, nullable=False)

    # --- config/model provenance ------------------------------------------
    config_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    model_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    mode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)

    # --- AlarmState mirror (nullable until the first commit_evaluation) ---
    phase: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    anomalous_streak: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    normal_streak: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_evaluated_at: Mapped[Optional[float]] = mapped_column(Float(53), nullable=True)
    phase_changed_at: Mapped[Optional[float]] = mapped_column(Float(53), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_observation_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    disposed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # --- last evaluation result (for restart hydration / debugging) -------
    last_result: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # --- scheduling / lease fencing ----------------------------------------
    next_due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    claimed_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # --- evidence retention: carried-forward "latest retained" pointer ----
    # Deliberately NOT a hard FK (that would be a circular state<->snapshot
    # dependency): the repository is the only writer of both tables and
    # ``prune`` is responsible for never deleting a row this column points
    # at while the alarm is live/not yet past its retention window.
    latest_evidence_snapshot_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    latest_evidence_evaluated_at: Mapped[Optional[float]] = mapped_column(Float(53), nullable=True)
    next_snapshot_sequence: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    # --- disposition / retirement ------------------------------------------
    disposed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    snapshots: Mapped[list["SmartMonitorSnapshotModel"]] = relationship(
        "SmartMonitorSnapshotModel",
        back_populates="state",
        cascade="all, delete-orphan",
        foreign_keys="SmartMonitorSnapshotModel.state_id",
    )


class SmartMonitorSnapshotModel(Base):
    """Append-only evidence/diagnostic snapshot for one state row.

    ``sequence`` is a monotonic per-state counter (assigned by the
    repository, never the DB) so that identity+sequence is a stable,
    content-independent key a caller can resolve later via
    ``resolve_snapshot``.
    """

    __tablename__ = "smart_monitor_snapshot"
    __table_args__ = (
        UniqueConstraint("state_id", "sequence", name="uq_smart_monitor_snapshot_identity_sequence"),
        Index("ix_smart_monitor_snapshot_lookup", "state_id", "evaluated_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    state_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("smart_monitor_state.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # "transition" | "diagnostic"
    phase: Mapped[str] = mapped_column(String(32), nullable=False)
    evaluated_at: Mapped[float] = mapped_column(Float(53), nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    state: Mapped[SmartMonitorStateModel] = relationship(
        "SmartMonitorStateModel",
        back_populates="snapshots",
        foreign_keys=[state_id],
    )
