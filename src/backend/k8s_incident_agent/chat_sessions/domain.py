"""Domain models, enums, value objects, and business state transitions for Chat Sessions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any
import uuid


# ==============================================================================
# ENUMS
# ==============================================================================

class IncidentStatus(str, Enum):
    OPEN = "OPEN"
    RECOVERY_PENDING = "RECOVERY_PENDING"
    CLOSED = "CLOSED"


class SessionKind(str, Enum):
    INCIDENT = "INCIDENT"
    ADHOC = "ADHOC"


class SessionStatus(str, Enum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"
    CLOSED = "CLOSED"


class ScopeType(str, Enum):
    SYSTEM = "SYSTEM"
    TARGET = "TARGET"
    LAB_SCENARIO = "LAB_SCENARIO"


class ActorSource(str, Enum):
    WEB = "WEB"
    TELEGRAM = "TELEGRAM"
    AGENT = "AGENT"
    SYSTEM = "SYSTEM"


# Alias for spec and prompt compatibility
ChatActorSource = ActorSource


class MessageRole(str, Enum):
    USER = "USER"
    ASSISTANT = "ASSISTANT"
    SYSTEM = "SYSTEM"


class ChatRunState(str, Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class BindingKind(str, Enum):
    ALERT_NOTIFICATION = "ALERT_NOTIFICATION"
    DISCUSSION_PROMPT = "DISCUSSION_PROMPT"
    ASSISTANT_REPLY = "ASSISTANT_REPLY"


class TitleSource(str, Enum):
    INCIDENT = "INCIDENT"
    LLM = "LLM"
    FALLBACK = "FALLBACK"


class TitleState(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    RETRYING = "RETRYING"
    READY = "READY"
    FAILED = "FAILED"


# ==============================================================================
# VALUE OBJECTS & IMMUTABLE CONTRACTS
# ==============================================================================

@dataclass(frozen=True)
class SessionScope:
    type: ScopeType
    target_id: str | None = None
    suite_id: str | None = None
    scenario_id: str | None = None
    lab_run_id: str | None = None

    def __post_init__(self) -> None:
        if self.type is ScopeType.TARGET and not self.target_id:
            raise ValueError("TARGET scope requires target_id")
        if self.type is ScopeType.LAB_SCENARIO and not (self.suite_id and self.scenario_id):
            raise ValueError("LAB_SCENARIO scope requires suite_id and scenario_id")
        if self.type is ScopeType.SYSTEM and any((self.target_id, self.suite_id, self.scenario_id, self.lab_run_id)):
            raise ValueError("SYSTEM scope cannot contain pinned identifiers")


@dataclass(frozen=True)
class ChatActor:
    source: ActorSource
    actor_id: str
    display_name: str | None = None

    def __post_init__(self) -> None:
        if not self.actor_id:
            raise ValueError("actor_id cannot be empty")


@dataclass(frozen=True)
class ChatHistoryMessage:
    id: str
    role: str
    content: str
    created_at: datetime


# ==============================================================================
# ENTITIES & AGGREGATES
# ==============================================================================

@dataclass
class IncidentCase:
    id: str
    correlation_key: str
    title: str
    status: IncidentStatus
    primary_target_id: str | None
    opened_at: datetime
    recovery_started_at: datetime | None = None
    close_after: datetime | None = None
    closed_at: datetime | None = None
    context_snapshot: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    version: int = 1
    claim_token: str | None = None
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    last_operational_activity_at: datetime | None = None
    activity_time_estimated: bool = False

    def __post_init__(self) -> None:
        if self.last_operational_activity_at is None:
            self.last_operational_activity_at = self.opened_at

    @classmethod
    def open(
        cls,
        correlation_key: str,
        title: str,
        primary_target_id: str | None,
        now: datetime,
        context_snapshot: dict[str, Any] | None = None,
        id: str | None = None,
    ) -> "IncidentCase":
        return cls(
            id=id or str(uuid.uuid4()),
            correlation_key=correlation_key,
            title=title,
            status=IncidentStatus.OPEN,
            primary_target_id=primary_target_id,
            opened_at=now,
            recovery_started_at=None,
            close_after=None,
            closed_at=None,
            context_snapshot=context_snapshot or {},
            created_at=now,
            updated_at=now,
            version=1,
            last_operational_activity_at=now,
            activity_time_estimated=False,
        )

    def begin_recovery(self, now: datetime, grace_seconds: int = 600) -> None:
        if self.status is IncidentStatus.CLOSED:
            raise ValueError("closed incident cannot begin recovery")
        self.status = IncidentStatus.RECOVERY_PENDING
        self.recovery_started_at = now
        self.close_after = now + timedelta(seconds=grace_seconds)
        self.updated_at = now
        if self.last_operational_activity_at is None or now > self.last_operational_activity_at:
            self.last_operational_activity_at = now
        self.activity_time_estimated = False

    def reopen(self, now: datetime) -> None:
        if self.status is IncidentStatus.CLOSED:
            raise ValueError("closed incident cannot be reopened")
        self.status = IncidentStatus.OPEN
        self.recovery_started_at = None
        self.close_after = None
        self.updated_at = now
        if self.last_operational_activity_at is None or now > self.last_operational_activity_at:
            self.last_operational_activity_at = now
        self.activity_time_estimated = False

    def close(self, now: datetime) -> None:
        self.status = IncidentStatus.CLOSED
        self.closed_at = now
        self.close_after = None
        self.updated_at = now
        if self.last_operational_activity_at is None or now > self.last_operational_activity_at:
            self.last_operational_activity_at = now
        self.activity_time_estimated = False


@dataclass
class IncidentAlert:
    incident_id: str
    alert_id: str
    fingerprint_snapshot: str
    alert_version_snapshot: int = 1
    correlation_rule: str = "fingerprint"
    attached_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    resolved_at: datetime | None = None
    last_seen_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def fingerprint(self) -> str:
        return self.fingerprint_snapshot

    @property
    def alert_version(self) -> int:
        return self.alert_version_snapshot

    def mark_resolved(self, resolved_at: datetime) -> None:
        self.resolved_at = resolved_at
        self.last_seen_at = resolved_at

    def touch(self, seen_at: datetime, version: int | None = None) -> None:
        self.last_seen_at = seen_at
        if version is not None:
            self.alert_version_snapshot = version
        self.resolved_at = None


@dataclass
class ChatSession:
    id: str
    kind: SessionKind
    status: SessionStatus
    incident_id: str | None
    title: str
    title_source: TitleSource
    scope: SessionScope
    created_by_source: ActorSource
    created_by_actor_id: str
    created_by_display_name: str | None = None
    has_operator_activity: bool = False
    next_event_sequence: int = 1
    title_state: TitleState = TitleState.NOT_REQUIRED
    title_attempt: int = 0
    title_available_at: datetime | None = None
    last_activity_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    archive_after: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    closed_at: datetime | None = None
    claim_token: str | None = None
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    llm_selection: dict[str, Any] | None = None
    llm_selection_revision: int = 0
    llm_title_execution: dict[str, Any] | None = None

    @property
    def created_by(self) -> ChatActor:
        return ChatActor(
            source=self.created_by_source,
            actor_id=self.created_by_actor_id,
            display_name=self.created_by_display_name,
        )

    @classmethod
    def for_incident(
        cls,
        incident_id: str,
        title: str,
        now: datetime,
        primary_target_id: str | None = None,
        id: str | None = None,
    ) -> "ChatSession":
        scope = (
            SessionScope(type=ScopeType.TARGET, target_id=primary_target_id)
            if primary_target_id
            else SessionScope(type=ScopeType.SYSTEM)
        )
        return cls(
            id=id or str(uuid.uuid4()),
            kind=SessionKind.INCIDENT,
            status=SessionStatus.ACTIVE,
            incident_id=incident_id,
            title=title,
            title_source=TitleSource.INCIDENT,
            title_state=TitleState.NOT_REQUIRED,
            scope=scope,
            created_by_source=ActorSource.SYSTEM,
            created_by_actor_id="system",
            created_by_display_name="System",
            has_operator_activity=False,
            next_event_sequence=1,
            last_activity_at=now,
            archive_after=None,
            created_at=now,
            updated_at=now,
            closed_at=None,
        )

    @classmethod
    def new_adhoc(
        cls,
        actor_id: str,
        now: datetime,
        scope: SessionScope | None = None,
        source: ActorSource = ActorSource.WEB,
        id: str | None = None,
        display_name: str | None = None,
    ) -> "ChatSession":
        resolved_scope = scope or SessionScope(type=ScopeType.SYSTEM)
        return cls(
            id=id or str(uuid.uuid4()),
            kind=SessionKind.ADHOC,
            status=SessionStatus.ACTIVE,
            incident_id=None,
            title="Cuộc hội thoại mới",
            title_source=TitleSource.FALLBACK,
            title_state=TitleState.NOT_REQUIRED,
            scope=resolved_scope,
            created_by_source=source,
            created_by_actor_id=actor_id,
            created_by_display_name=display_name,
            has_operator_activity=False,
            next_event_sequence=1,
            last_activity_at=now,
            archive_after=now + timedelta(hours=24),
            created_at=now,
            updated_at=now,
            closed_at=None,
        )

    def touch(self, now: datetime, ttl_hours: int = 24) -> None:
        if self.status is SessionStatus.CLOSED:
            raise ValueError("closed session cannot be modified")
        self.last_activity_at = now
        self.updated_at = now
        if self.kind is SessionKind.ADHOC:
            self.archive_after = now + timedelta(hours=ttl_hours)

    def archive(self, now: datetime) -> None:
        if self.status is SessionStatus.CLOSED:
            raise ValueError("closed session cannot be archived")
        if self.kind is not SessionKind.ADHOC:
            raise ValueError("incident sessions cannot be archived")
        self.status = SessionStatus.ARCHIVED
        self.updated_at = now

    def activate(self, now: datetime, ttl_hours: int = 24) -> None:
        if self.status is SessionStatus.CLOSED:
            raise ValueError("closed session cannot be activated")
        self.status = SessionStatus.ACTIVE
        self.last_activity_at = now
        self.updated_at = now
        if self.kind is SessionKind.ADHOC:
            self.archive_after = now + timedelta(hours=ttl_hours)

    def close(self, now: datetime) -> None:
        self.status = SessionStatus.CLOSED
        self.closed_at = now
        self.archive_after = None
        self.updated_at = now

    def update_scope(self, new_scope: SessionScope, now: datetime) -> None:
        if self.status is SessionStatus.CLOSED:
            raise ValueError("closed session cannot be modified")
        if self.kind is SessionKind.INCIDENT:
            raise ValueError("incident session scope is derived and cannot be manually modified")
        self.scope = new_scope
        self.touch(now)

    def allocate_next_sequence(self) -> int:
        seq = self.next_event_sequence
        self.next_event_sequence += 1
        return seq

    def record_operator_activity(self, now: datetime) -> None:
        self.has_operator_activity = True
        self.touch(now)


@dataclass
class ChatMessage:
    id: str
    session_id: str
    role: MessageRole | str
    actor_source: ActorSource
    actor_id: str
    content: str
    created_at: datetime
    actor_display_name: str | None = None
    run_id: str | None = None
    external_channel: str | None = None
    external_chat_id: str | None = None
    external_message_id: str | None = None

    @property
    def actor(self) -> ChatActor:
        return ChatActor(
            source=self.actor_source if isinstance(self.actor_source, ActorSource) else ActorSource(self.actor_source),
            actor_id=self.actor_id,
            display_name=self.actor_display_name,
        )


@dataclass
class ChatRun:
    id: str
    session_id: str
    input_message_id: str | None
    state: ChatRunState
    started_at: datetime
    lease_expires_at: datetime
    claim_token: str
    claimed_by: str
    completed_at: datetime | None = None
    last_error_code: str | None = None
    error_message: str | None = None
    llm_execution: dict[str, Any] | None = None

    @property
    def error_code(self) -> str | None:
        return self.last_error_code

    @error_code.setter
    def error_code(self, value: str | None) -> None:
        self.last_error_code = value

    def is_expired(self, now: datetime) -> bool:
        return now >= self.lease_expires_at

    def complete(self, now: datetime) -> None:
        self.state = ChatRunState.COMPLETED
        self.completed_at = now

    def fail(self, error_code: str, now: datetime, error_message: str | None = None) -> None:
        self.state = ChatRunState.FAILED
        self.last_error_code = error_code
        self.error_message = error_message
        self.completed_at = now

    def cancel(self, now: datetime) -> None:
        self.state = ChatRunState.CANCELLED
        self.completed_at = now


@dataclass(frozen=True)
class ChatRunClaim:
    run: ChatRun


SessionRunClaim = ChatRunClaim


@dataclass
class ChatSessionEvent:
    id: str
    session_id: str
    sequence: int
    event_type: str
    payload: dict[str, Any]
    created_at: datetime
    run_id: str | None = None
    actor_source: ActorSource | None = None
    actor_id: str | None = None

    @property
    def type(self) -> str:
        return self.event_type

    @property
    def actor(self) -> ChatActor | None:
        if self.actor_source and self.actor_id:
            return ChatActor(
                source=self.actor_source if isinstance(self.actor_source, ActorSource) else ActorSource(self.actor_source),
                actor_id=self.actor_id,
            )
        return None


@dataclass
class ChatChannelBinding:
    id: str
    session_id: str
    channel: str
    external_chat_id: str
    external_message_id: str
    binding_kind: BindingKind
    created_at: datetime
    notification_thread_id: str | None = None

    @property
    def kind(self) -> BindingKind:
        return self.binding_kind
