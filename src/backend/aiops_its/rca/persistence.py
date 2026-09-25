from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from aiops_its.rca.trace import trace_event_from_dict


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class RcaRunModel(Base):
    __tablename__ = "rca_run"
    __table_args__ = (
        UniqueConstraint("alert_id", "analysis_version", name="uq_rca_run_alert_version"),
        Index(
            "ix_rca_run_due",
            "available_at",
            "started_at",
            "id",
            postgresql_where=text("state = 'QUEUED'"),
            sqlite_where=text("state = 'QUEUED'"),
        ),
        Index(
            "ix_rca_run_expired_lease",
            "lease_expires_at",
            postgresql_where=text("state IN ('COLLECTING_CONTEXT', 'ANALYZING')"),
            sqlite_where=text("state IN ('COLLECTING_CONTEXT', 'ANALYZING')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    alert_id: Mapped[str] = mapped_column(String(64), ForeignKey("alert_record.id"), nullable=False, index=True)
    analysis_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    provider: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    claimed_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    evidences: Mapped[List["EvidenceReferenceModel"]] = relationship(
        "EvidenceReferenceModel", back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )
    report: Mapped[Optional["RcaReportModel"]] = relationship(
        "RcaReportModel", back_populates="run", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )

    def to_domain(self) -> RcaRun:
        domain_evidences = [e.to_domain() for e in self.evidences]
        domain_report = self.report.to_domain() if self.report else None
        return RcaRun(
            id=self.id,
            alert_id=self.alert_id,
            analysis_version=self.analysis_version,
            state=RcaState(self.state),
            provider=self.provider,
            model=self.model,
            started_at=_ensure_utc(self.started_at),
            completed_at=_ensure_utc(self.completed_at),
            error_code=self.error_code,
            evidences=domain_evidences,
            report=domain_report,
            claimed_at=_ensure_utc(self.claimed_at),
            available_at=_ensure_utc(self.available_at),
            lease_expires_at=_ensure_utc(self.lease_expires_at),
            claim_token=self.claim_token,
            claimed_by=self.claimed_by,
            attempt=self.attempt,
            last_error=self.last_error,
            updated_at=_ensure_utc(self.updated_at),
        )


class EvidenceReferenceModel(Base):
    __tablename__ = "evidence_reference"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("rca_run.id"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    query_template_id: Mapped[str] = mapped_column(String(128), nullable=False)
    parameters: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    time_range: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    redacted_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    parsed: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    profile_metadata: Mapped[Dict[str, Any]] = mapped_column(
        "metadata", JSON, default=dict, nullable=False
    )
    freshness: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    run: Mapped[RcaRunModel] = relationship("RcaRunModel", back_populates="evidences")

    def to_domain(self) -> EvidenceReference:
        return EvidenceReference(
            id=self.id,
            run_id=self.run_id,
            type=self.type,
            query_template_id=self.query_template_id,
            parameters=self.parameters or {},
            time_range=self.time_range or {},
            checksum=self.checksum,
            redacted_excerpt=self.redacted_excerpt,
            freshness=self.freshness,
            parsed=self.parsed or [],
            metadata=self.profile_metadata or {},
        )


class RcaReportModel(Base):
    __tablename__ = "rca_report"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("rca_run.id"), unique=True, nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    root_causes: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, nullable=False)
    suggested_actions: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, nullable=False)
    missing_data: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    overall_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), default="1.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    agent_thoughts: Mapped[Optional[List[str]]] = mapped_column(JSON, default=list, nullable=True)
    tool_calls: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, default=list, nullable=True)
    trace_events: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(
        JSON, default=list, nullable=True, server_default=text("'[]'")
    )

    run: Mapped[RcaRunModel] = relationship("RcaRunModel", back_populates="report")

    def to_domain(self) -> RcaReport:
        return RcaReport(
            id=self.id,
            run_id=self.run_id,
            summary=self.summary,
            root_causes=self.root_causes or [],
            suggested_actions=self.suggested_actions or [],
            missing_data=self.missing_data or [],
            overall_confidence=self.overall_confidence,
            schema_version=self.schema_version,
            created_at=self.created_at,
            agent_thoughts=self.agent_thoughts or [],
            tool_calls=self.tool_calls or [],
            trace_events=[trace_event_from_dict(event) for event in (self.trace_events or [])],
        )


import aiops_its.rca.live_trace  # noqa: F401,E402
