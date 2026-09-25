"""SQLAlchemy models for durable incident cases, chat sessions, runs, and events."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ChatChannelBinding,
    ChatMessage,
    ChatRun,
    ChatRunState,
    ChatSession,
    ChatSessionEvent,
    IncidentAlert,
    IncidentCase,
    IncidentStatus,
    MessageRole,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from aiops_its.platform_kernel.database import Base
import aiops_its.alerts.persistence  # noqa: F401
import aiops_its.rca.persistence  # noqa: F401
import aiops_its.notifications.persistence  # noqa: F401


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class IncidentCaseModel(Base):
    __tablename__ = "incident_case"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OPEN', 'RECOVERY_PENDING', 'CLOSED')",
            name="ck_incident_case_status",
        ),
        Index("ix_incident_case_correlation_status", "correlation_key", "status"),
        Index(
            "uq_incident_case_active_correlation",
            "correlation_key",
            unique=True,
            postgresql_where=text("status IN ('OPEN', 'RECOVERY_PENDING')"),
            sqlite_where=text("status IN ('OPEN', 'RECOVERY_PENDING')"),
        ),
        Index(
            "ix_incident_case_close_due",
            "status",
            "close_after",
        ),
        Index("ix_incident_case_lease", "lease_expires_at"),
        Index("ix_incident_case_activity", "last_operational_activity_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    correlation_key: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=IncidentStatus.OPEN.value)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    primary_target_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    recovery_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    context_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_operational_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    activity_time_estimated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    def to_domain(self) -> IncidentCase:
        return IncidentCase(
            id=self.id,
            correlation_key=self.correlation_key,
            status=IncidentStatus(self.status),
            title=self.title,
            primary_target_id=self.primary_target_id,
            opened_at=_ensure_utc(self.opened_at),
            recovery_started_at=_ensure_utc(self.recovery_started_at),
            close_after=_ensure_utc(self.close_after),
            closed_at=_ensure_utc(self.closed_at),
            context_snapshot=self.context_snapshot or {},
            created_at=_ensure_utc(self.created_at),
            updated_at=_ensure_utc(self.updated_at),
            version=self.version,
            claim_token=self.claim_token,
            claimed_by=self.claimed_by,
            lease_expires_at=_ensure_utc(self.lease_expires_at),
            last_operational_activity_at=_ensure_utc(self.last_operational_activity_at) or _ensure_utc(self.opened_at),
            activity_time_estimated=bool(self.activity_time_estimated),
        )

    @classmethod
    def from_domain(cls, entity: IncidentCase) -> IncidentCaseModel:
        return cls(
            id=entity.id,
            correlation_key=entity.correlation_key,
            status=entity.status.value,
            title=entity.title,
            primary_target_id=entity.primary_target_id,
            opened_at=entity.opened_at,
            recovery_started_at=entity.recovery_started_at,
            close_after=entity.close_after,
            closed_at=entity.closed_at,
            context_snapshot=entity.context_snapshot or {},
            created_at=entity.created_at,
            updated_at=entity.updated_at,
            version=entity.version,
            claim_token=entity.claim_token,
            claimed_by=entity.claimed_by,
            lease_expires_at=entity.lease_expires_at,
            last_operational_activity_at=entity.last_operational_activity_at or entity.opened_at,
            activity_time_estimated=entity.activity_time_estimated,
        )


class IncidentAlertModel(Base):
    __tablename__ = "incident_alert"
    __table_args__ = (
        Index("ix_incident_alert_alert_id", "alert_id"),
        Index("ix_incident_alert_fingerprint", "fingerprint"),
    )

    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incident_case.id", ondelete="CASCADE"), primary_key=True
    )
    alert_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("alert_record.id", ondelete="CASCADE"), primary_key=True
    )
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    alert_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    correlation_rule: Mapped[str] = mapped_column(String(64), nullable=False, default="fingerprint")
    attached_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    def to_domain(self) -> IncidentAlert:
        return IncidentAlert(
            incident_id=self.incident_id,
            alert_id=self.alert_id,
            fingerprint_snapshot=self.fingerprint,
            alert_version_snapshot=self.alert_version,
            correlation_rule=self.correlation_rule,
            attached_at=_ensure_utc(self.attached_at),
            resolved_at=_ensure_utc(self.resolved_at),
            last_seen_at=_ensure_utc(self.last_seen_at),
        )

    @classmethod
    def from_domain(cls, entity: IncidentAlert) -> IncidentAlertModel:
        return cls(
            incident_id=entity.incident_id,
            alert_id=entity.alert_id,
            fingerprint=entity.fingerprint_snapshot,
            alert_version=entity.alert_version_snapshot,
            correlation_rule=entity.correlation_rule,
            attached_at=entity.attached_at,
            resolved_at=entity.resolved_at,
            last_seen_at=entity.last_seen_at,
        )


class ChatSessionModel(Base):
    __tablename__ = "chat_session"
    __table_args__ = (
        UniqueConstraint("incident_id", name="uq_chat_session_incident_id"),
        CheckConstraint("kind IN ('INCIDENT', 'ADHOC')", name="ck_chat_session_kind"),
        CheckConstraint("status IN ('ACTIVE', 'ARCHIVED', 'CLOSED')", name="ck_chat_session_status"),
        CheckConstraint(
            "title_state IN ('NOT_REQUIRED', 'PENDING', 'RETRYING', 'READY', 'FAILED')",
            name="ck_chat_session_title_state",
        ),
        CheckConstraint(
            "title_source IN ('INCIDENT', 'LLM', 'FALLBACK')",
            name="ck_chat_session_title_source",
        ),
        CheckConstraint(
            "scope_type IN ('SYSTEM', 'TARGET', 'LAB_SCENARIO')",
            name="ck_chat_session_scope_type",
        ),
        CheckConstraint(
            "created_by_source IN ('WEB', 'TELEGRAM', 'AGENT', 'SYSTEM')",
            name="ck_chat_session_created_source",
        ),
        CheckConstraint(
            "(kind != 'INCIDENT') OR (incident_id IS NOT NULL)",
            name="ck_chat_session_incident_req",
        ),
        CheckConstraint(
            "(kind != 'ADHOC') OR (incident_id IS NULL)",
            name="ck_chat_session_adhoc_req",
        ),
        Index(
            "ix_chat_session_actor_status",
            "created_by_actor_id",
            "status",
            "last_activity_at",
            "id",
        ),
        Index("ix_chat_session_last_activity", "last_activity_at", "id"),
        Index(
            "ix_chat_session_archive_due",
            "status",
            "archive_after",
        ),
        Index(
            "ix_chat_session_title_due",
            "title_state",
            "title_available_at",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    incident_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("incident_case.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=SessionStatus.ACTIVE.value)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    title_state: Mapped[str] = mapped_column(String(32), nullable=False, default=TitleState.NOT_REQUIRED.value)
    title_source: Mapped[str] = mapped_column(String(32), nullable=False, default=TitleSource.INCIDENT.value)
    title_attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title_available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False, default=ScopeType.SYSTEM.value)
    target_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    suite_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    scenario_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lab_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    context_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True, default=dict)
    created_by_source: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by_actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_by_display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    has_operator_activity: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    next_event_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    archive_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    def to_domain(self) -> ChatSession:
        scope = SessionScope(
            type=ScopeType(self.scope_type),
            target_id=self.target_id,
            suite_id=self.suite_id,
            scenario_id=self.scenario_id,
            lab_run_id=self.lab_run_id,
        )
        return ChatSession(
            id=self.id,
            kind=SessionKind(self.kind),
            status=SessionStatus(self.status),
            incident_id=self.incident_id,
            title=self.title,
            title_source=TitleSource(self.title_source),
            title_state=TitleState(self.title_state),
            title_attempt=self.title_attempt,
            title_available_at=_ensure_utc(self.title_available_at),
            scope=scope,
            created_by_source=ActorSource(self.created_by_source),
            created_by_actor_id=self.created_by_actor_id,
            created_by_display_name=self.created_by_display_name,
            has_operator_activity=self.has_operator_activity,
            next_event_sequence=self.next_event_sequence,
            last_activity_at=_ensure_utc(self.last_activity_at),
            archive_after=_ensure_utc(self.archive_after),
            closed_at=_ensure_utc(self.closed_at),
            created_at=_ensure_utc(self.created_at),
            updated_at=_ensure_utc(self.updated_at),
            claim_token=self.claim_token,
            claimed_by=self.claimed_by,
            lease_expires_at=_ensure_utc(self.lease_expires_at),
        )

    @classmethod
    def from_domain(cls, entity: ChatSession) -> ChatSessionModel:
        return cls(
            id=entity.id,
            incident_id=entity.incident_id,
            kind=entity.kind.value,
            status=entity.status.value,
            title=entity.title,
            title_source=entity.title_source.value,
            title_state=entity.title_state.value,
            title_attempt=entity.title_attempt,
            title_available_at=entity.title_available_at,
            scope_type=entity.scope.type.value,
            target_id=entity.scope.target_id,
            suite_id=entity.scope.suite_id,
            scenario_id=entity.scope.scenario_id,
            lab_run_id=entity.scope.lab_run_id,
            context_snapshot={},
            created_by_source=entity.created_by_source.value if hasattr(entity.created_by_source, "value") else str(entity.created_by_source),
            created_by_actor_id=entity.created_by_actor_id,
            created_by_display_name=entity.created_by_display_name,
            has_operator_activity=entity.has_operator_activity,
            next_event_sequence=entity.next_event_sequence,
            last_activity_at=entity.last_activity_at,
            archive_after=entity.archive_after,
            closed_at=entity.closed_at,
            claim_token=entity.claim_token,
            claimed_by=entity.claimed_by,
            lease_expires_at=entity.lease_expires_at,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
        )


class ChatMessageModel(Base):
    __tablename__ = "chat_message"
    __table_args__ = (
        Index("ix_chat_message_session_created", "session_id", "created_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chat_session.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("chat_run.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_source: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    def to_domain(self) -> ChatMessage:
        return ChatMessage(
            id=self.id,
            session_id=self.session_id,
            run_id=self.run_id,
            role=self.role,
            actor_source=ActorSource(self.actor_source),
            actor_id=self.actor_id,
            actor_display_name=self.actor_display_name,
            content=self.content,
            created_at=_ensure_utc(self.created_at),
        )

    @classmethod
    def from_domain(cls, entity: ChatMessage) -> ChatMessageModel:
        role_val = entity.role.value if hasattr(entity.role, "value") else str(entity.role)
        source_val = entity.actor_source.value if hasattr(entity.actor_source, "value") else str(entity.actor_source)
        return cls(
            id=entity.id,
            session_id=entity.session_id,
            run_id=entity.run_id,
            role=role_val,
            actor_source=source_val,
            actor_id=entity.actor_id,
            actor_display_name=entity.actor_display_name,
            content=entity.content,
            created_at=entity.created_at,
        )


class ChatRunModel(Base):
    __tablename__ = "chat_run"
    __table_args__ = (
        CheckConstraint(
            "state IN ('RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED')",
            name="ck_chat_run_state",
        ),
        Index("ix_chat_run_session_state", "session_id", "state"),
        Index(
            "uq_chat_run_session_running",
            "session_id",
            unique=True,
            postgresql_where=text("state = 'RUNNING'"),
            sqlite_where=text("state = 'RUNNING'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chat_session.id", ondelete="CASCADE"), nullable=False, index=True
    )
    state: Mapped[str] = mapped_column(String(32), nullable=False, default=ChatRunState.RUNNING.value)
    claim_token: Mapped[str] = mapped_column(String(64), nullable=False)
    claimed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    def to_domain(self) -> ChatRun:
        return ChatRun(
            id=self.id,
            session_id=self.session_id,
            input_message_id=None,
            state=ChatRunState(self.state),
            started_at=_ensure_utc(self.started_at),
            completed_at=_ensure_utc(self.completed_at),
            lease_expires_at=_ensure_utc(self.lease_expires_at),
            claim_token=self.claim_token,
            claimed_by=self.claimed_by,
            last_error_code=self.error_code,
        )

    @classmethod
    def from_domain(cls, entity: ChatRun) -> ChatRunModel:
        return cls(
            id=entity.id,
            session_id=entity.session_id,
            state=entity.state.value if hasattr(entity.state, "value") else str(entity.state),
            claim_token=entity.claim_token,
            claimed_by=entity.claimed_by,
            lease_expires_at=entity.lease_expires_at,
            error_code=entity.last_error_code,
            started_at=entity.started_at,
            completed_at=entity.completed_at,
        )


class ChatSessionEventModel(Base):
    __tablename__ = "chat_session_event"
    __table_args__ = (
        UniqueConstraint("session_id", "sequence", name="uq_chat_session_event_seq"),
        Index("ix_chat_session_event_lookup", "session_id", "sequence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chat_session.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("chat_run.id", ondelete="SET NULL"), nullable=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    actor_source: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    def to_domain(self) -> ChatSessionEvent:
        return ChatSessionEvent(
            id=self.id,
            session_id=self.session_id,
            sequence=self.sequence,
            run_id=self.run_id,
            event_type=self.event_type,
            payload=self.payload or {},
            actor_source=ActorSource(self.actor_source) if self.actor_source else None,
            actor_id=self.actor_id,
            created_at=_ensure_utc(self.created_at),
        )

    @classmethod
    def from_domain(cls, entity: ChatSessionEvent) -> ChatSessionEventModel:
        source_val = entity.actor_source.value if (entity.actor_source and hasattr(entity.actor_source, "value")) else entity.actor_source
        return cls(
            id=entity.id,
            session_id=entity.session_id,
            sequence=entity.sequence,
            run_id=entity.run_id,
            event_type=entity.event_type,
            payload=entity.payload or {},
            actor_source=source_val or "SYSTEM",
            actor_id=entity.actor_id or "system",
            created_at=entity.created_at,
        )


class ChatChannelBindingModel(Base):
    __tablename__ = "chat_channel_binding"
    __table_args__ = (
        CheckConstraint(
            "binding_kind IN ('ALERT_NOTIFICATION', 'DISCUSSION_PROMPT', 'ASSISTANT_REPLY')",
            name="ck_chat_channel_binding_kind",
        ),
        UniqueConstraint(
            "channel", "external_chat_id", "external_message_id", name="uq_chat_channel_binding_target"
        ),
        Index("ix_chat_channel_binding_session_id", "session_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chat_session.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="TELEGRAM")
    external_chat_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    binding_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    notification_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    def to_domain(self) -> ChatChannelBinding:
        return ChatChannelBinding(
            id=self.id,
            session_id=self.session_id,
            channel=self.channel,
            external_chat_id=self.external_chat_id,
            external_message_id=self.external_message_id,
            binding_kind=BindingKind(self.binding_kind),
            notification_thread_id=self.notification_thread_id,
            created_at=_ensure_utc(self.created_at),
        )

    @classmethod
    def from_domain(cls, entity: ChatChannelBinding) -> ChatChannelBindingModel:
        return cls(
            id=entity.id,
            session_id=entity.session_id,
            channel=entity.channel,
            external_chat_id=entity.external_chat_id,
            external_message_id=entity.external_message_id,
            binding_kind=entity.binding_kind.value if hasattr(entity.binding_kind, "value") else str(entity.binding_kind),
            notification_thread_id=entity.notification_thread_id,
            created_at=entity.created_at,
        )
