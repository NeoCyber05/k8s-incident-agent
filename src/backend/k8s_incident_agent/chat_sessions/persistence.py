"""Data models for durable incident cases, chat sessions, runs, and events."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from k8s_incident_agent.chat_sessions.domain import (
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


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class IncidentCaseModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    correlation_key: str = ""
    status: str = IncidentStatus.OPEN.value
    title: str = ""
    primary_target_id: str | None = None
    opened_at: datetime = field(default_factory=utc_now)
    recovery_started_at: datetime | None = None
    close_after: datetime | None = None
    closed_at: datetime | None = None
    context_snapshot: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    version: int = 1
    claim_token: str | None = None
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    last_operational_activity_at: datetime = field(default_factory=utc_now)
    activity_time_estimated: bool = False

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


@dataclass
class IncidentAlertModel:
    incident_id: str
    alert_id: str
    fingerprint: str
    alert_version: int = 1
    correlation_rule: str = "fingerprint"
    attached_at: datetime = field(default_factory=utc_now)
    resolved_at: datetime | None = None
    last_seen_at: datetime = field(default_factory=utc_now)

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


@dataclass
class ChatSessionModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    incident_id: str | None = None
    kind: str = SessionKind.ADHOC.value
    status: str = SessionStatus.ACTIVE.value
    title: str = ""
    title_state: str = TitleState.NOT_REQUIRED.value
    title_source: str = TitleSource.INCIDENT.value
    title_attempt: int = 0
    title_available_at: datetime | None = None
    scope_type: str = ScopeType.SYSTEM.value
    target_id: str | None = None
    suite_id: str | None = None
    scenario_id: str | None = None
    lab_run_id: str | None = None
    context_snapshot: dict[str, Any] | None = field(default_factory=dict)
    llm_selection: dict[str, Any] | None = None
    llm_selection_revision: int = 0
    llm_title_execution: dict[str, Any] | None = None
    created_by_source: str = ActorSource.SYSTEM.value
    created_by_actor_id: str = "system"
    created_by_display_name: str | None = None
    has_operator_activity: bool = False
    next_event_sequence: int = 1
    last_activity_at: datetime = field(default_factory=utc_now)
    archive_after: datetime | None = None
    closed_at: datetime | None = None
    claim_token: str | None = None
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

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
            llm_selection=self.llm_selection,
            llm_selection_revision=self.llm_selection_revision,
            llm_title_execution=self.llm_title_execution,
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
            llm_selection=entity.llm_selection,
            llm_selection_revision=entity.llm_selection_revision,
            llm_title_execution=entity.llm_title_execution,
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


@dataclass
class ChatMessageModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    session_id: str = ""
    run_id: str | None = None
    role: str = ""
    actor_source: str = ""
    actor_id: str = ""
    actor_display_name: str | None = None
    content: str = ""
    created_at: datetime = field(default_factory=utc_now)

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


@dataclass
class ChatRunModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    session_id: str = ""
    state: str = ChatRunState.RUNNING.value
    claim_token: str = ""
    claimed_by: str = ""
    lease_expires_at: datetime = field(default_factory=utc_now)
    error_code: str | None = None
    llm_execution: dict[str, Any] | None = None
    started_at: datetime = field(default_factory=utc_now)
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)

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
            llm_execution=self.llm_execution,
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
            llm_execution=entity.llm_execution,
            started_at=entity.started_at,
            completed_at=entity.completed_at,
        )


@dataclass
class ChatSessionEventModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    session_id: str = ""
    run_id: str | None = None
    sequence: int = 0
    event_type: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    actor_source: str = ""
    actor_id: str = ""
    created_at: datetime = field(default_factory=utc_now)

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


@dataclass
class ChatChannelBindingModel:
    id: str = field(default_factory=lambda: str(uuid4()))
    session_id: str = ""
    channel: str = "TELEGRAM"
    external_chat_id: str = ""
    external_message_id: str = ""
    binding_kind: str = ""
    notification_thread_id: str | None = None
    created_at: datetime = field(default_factory=utc_now)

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


ChatSessionModel.__tablename__ = "chat_session"
IncidentCaseModel.__tablename__ = "incident_case"
IncidentAlertModel.__tablename__ = "incident_alert"
ChatMessageModel.__tablename__ = "chat_message"
ChatRunModel.__tablename__ = "chat_run"
ChatSessionEventModel.__tablename__ = "chat_session_event"
ChatChannelBindingModel.__tablename__ = "chat_channel_binding"
