"""Document factories and serializers for incidents and chat sessions MongoDB documents."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    BindingKind,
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


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def new_adhoc_session_document(session_id: str, owner_id: str) -> dict[str, Any]:
    """Create a minimal valid ad-hoc session document conforming to chat_sessions JSON Schema."""
    now = datetime.now(timezone.utc)
    return {
        "_id": session_id,
        "incident_id": None,
        "kind": "ADHOC",
        "status": "ACTIVE",
        "title": "Ad-hoc Session",
        "title_state": "NOT_REQUIRED",
        "title_source": "FALLBACK",
        "title_attempt": 0,
        "title_available_at": None,
        "scope_type": "SYSTEM",
        "target_id": None,
        "suite_id": None,
        "scenario_id": None,
        "lab_run_id": None,
        "created_by_source": "WEB",
        "created_by_actor_id": owner_id,
        "created_by_display_name": None,
        "has_operator_activity": False,
        "next_event_sequence": 1,
        "last_activity_at": now,
        "archive_after": None,
        "closed_at": None,
        "claim_token": None,
        "claimed_by": None,
        "lease_expires_at": None,
        "created_at": now,
        "updated_at": now,
    }


def incident_to_document(incident: IncidentCase) -> dict[str, Any]:
    """Convert an IncidentCase domain entity into a MongoDB BSON document."""
    return {
        "_id": incident.id,
        "correlation_key": incident.correlation_key,
        "status": incident.status.value if isinstance(incident.status, IncidentStatus) else str(incident.status),
        "title": incident.title,
        "primary_target_id": incident.primary_target_id,
        "opened_at": _ensure_utc(incident.opened_at),
        "recovery_started_at": _ensure_utc(incident.recovery_started_at),
        "close_after": _ensure_utc(incident.close_after),
        "closed_at": _ensure_utc(incident.closed_at),
        "context_snapshot": dict(incident.context_snapshot or {}),
        "created_at": _ensure_utc(incident.created_at),
        "updated_at": _ensure_utc(incident.updated_at),
        "version": int(incident.version),
        "claim_token": incident.claim_token,
        "claimed_by": incident.claimed_by,
        "lease_expires_at": _ensure_utc(incident.lease_expires_at),
        "last_operational_activity_at": _ensure_utc(incident.last_operational_activity_at or incident.opened_at),
        "activity_time_estimated": bool(incident.activity_time_estimated),
    }


def incident_from_document(doc: dict[str, Any]) -> IncidentCase:
    """Reconstruct an IncidentCase domain entity from a MongoDB BSON document."""
    status_str = doc.get("status", "OPEN")
    status = IncidentStatus(status_str) if status_str in IncidentStatus._value2member_map_ else IncidentStatus.OPEN
    return IncidentCase(
        id=doc["_id"],
        correlation_key=doc["correlation_key"],
        title=doc["title"],
        status=status,
        primary_target_id=doc.get("primary_target_id"),
        opened_at=_ensure_utc(doc["opened_at"]),
        recovery_started_at=_ensure_utc(doc.get("recovery_started_at")),
        close_after=_ensure_utc(doc.get("close_after")),
        closed_at=_ensure_utc(doc.get("closed_at")),
        context_snapshot=doc.get("context_snapshot", {}),
        created_at=_ensure_utc(doc.get("created_at")),
        updated_at=_ensure_utc(doc.get("updated_at")),
        version=int(doc.get("version", 1)),
        claim_token=doc.get("claim_token"),
        claimed_by=doc.get("claimed_by"),
        lease_expires_at=_ensure_utc(doc.get("lease_expires_at")),
        last_operational_activity_at=_ensure_utc(doc.get("last_operational_activity_at")),
        activity_time_estimated=bool(doc.get("activity_time_estimated", False)),
    )


def incident_alert_to_document(link: IncidentAlert) -> dict[str, Any]:
    """Convert an IncidentAlert domain link entity into a MongoDB BSON document."""
    return {
        "_id": f"{link.incident_id}:{link.alert_id}",
        "incident_id": link.incident_id,
        "alert_id": link.alert_id,
        "fingerprint": link.fingerprint_snapshot,
        "alert_version": int(link.alert_version_snapshot),
        "correlation_rule": link.correlation_rule,
        "attached_at": _ensure_utc(link.attached_at),
        "resolved_at": _ensure_utc(link.resolved_at),
        "last_seen_at": _ensure_utc(link.last_seen_at),
    }


def incident_alert_from_document(doc: dict[str, Any]) -> IncidentAlert:
    """Reconstruct an IncidentAlert domain link entity from a MongoDB BSON document."""
    return IncidentAlert(
        incident_id=doc["incident_id"],
        alert_id=doc["alert_id"],
        fingerprint_snapshot=doc["fingerprint"],
        alert_version_snapshot=int(doc.get("alert_version", 1)),
        correlation_rule=doc.get("correlation_rule", "fingerprint"),
        attached_at=_ensure_utc(doc["attached_at"]),
        resolved_at=_ensure_utc(doc.get("resolved_at")),
        last_seen_at=_ensure_utc(doc["last_seen_at"]),
    )


def chat_session_to_document(session: ChatSession) -> dict[str, Any]:
    """Convert a ChatSession domain entity into a MongoDB BSON document."""
    return {
        "_id": session.id,
        "incident_id": session.incident_id,
        "kind": session.kind.value if isinstance(session.kind, SessionKind) else str(session.kind),
        "status": session.status.value if isinstance(session.status, SessionStatus) else str(session.status),
        "title": session.title,
        "title_state": session.title_state.value if isinstance(session.title_state, TitleState) else str(session.title_state),
        "title_source": session.title_source.value if isinstance(session.title_source, TitleSource) else str(session.title_source),
        "title_attempt": int(session.title_attempt),
        "title_available_at": _ensure_utc(session.title_available_at),
        "scope_type": session.scope.type.value if isinstance(session.scope.type, ScopeType) else str(session.scope.type),
        "target_id": session.scope.target_id,
        "suite_id": session.scope.suite_id,
        "scenario_id": session.scope.scenario_id,
        "lab_run_id": session.scope.lab_run_id,
        "created_by_source": session.created_by_source.value if isinstance(session.created_by_source, ActorSource) else str(session.created_by_source),
        "created_by_actor_id": session.created_by_actor_id,
        "created_by_display_name": session.created_by_display_name,
        "has_operator_activity": bool(session.has_operator_activity),
        "next_event_sequence": int(session.next_event_sequence),
        "last_activity_at": _ensure_utc(session.last_activity_at),
        "archive_after": _ensure_utc(session.archive_after),
        "closed_at": _ensure_utc(session.closed_at),
        "claim_token": session.claim_token,
        "claimed_by": session.claimed_by,
        "lease_expires_at": _ensure_utc(session.lease_expires_at),
        "created_at": _ensure_utc(session.created_at),
        "updated_at": _ensure_utc(session.updated_at),
    }


def chat_session_from_document(doc: dict[str, Any]) -> ChatSession:
    """Reconstruct a ChatSession domain entity from a MongoDB BSON document."""
    kind_str = doc.get("kind", "INCIDENT")
    kind = SessionKind(kind_str) if kind_str in SessionKind._value2member_map_ else SessionKind.INCIDENT
    status_str = doc.get("status", "ACTIVE")
    status = SessionStatus(status_str) if status_str in SessionStatus._value2member_map_ else SessionStatus.ACTIVE
    scope_type_str = doc.get("scope_type", "SYSTEM")
    scope_type = ScopeType(scope_type_str) if scope_type_str in ScopeType._value2member_map_ else ScopeType.SYSTEM

    scope = SessionScope(
        type=scope_type,
        target_id=doc.get("target_id"),
        suite_id=doc.get("suite_id"),
        scenario_id=doc.get("scenario_id"),
        lab_run_id=doc.get("lab_run_id"),
    )

    title_source_str = doc.get("title_source", "INCIDENT")
    title_source = TitleSource(title_source_str) if title_source_str in TitleSource._value2member_map_ else TitleSource.INCIDENT
    title_state_str = doc.get("title_state", "READY")
    title_state = TitleState(title_state_str) if title_state_str in TitleState._value2member_map_ else TitleState.READY
    actor_src_str = doc.get("created_by_source", "SYSTEM")
    actor_source = ActorSource(actor_src_str) if actor_src_str in ActorSource._value2member_map_ else ActorSource.SYSTEM

    return ChatSession(
        id=doc["_id"],
        kind=kind,
        status=status,
        incident_id=doc.get("incident_id"),
        title=doc.get("title", ""),
        title_source=title_source,
        scope=scope,
        created_by_source=actor_source,
        created_by_actor_id=doc.get("created_by_actor_id", "system"),
        created_by_display_name=doc.get("created_by_display_name"),
        has_operator_activity=bool(doc.get("has_operator_activity", False)),
        title_state=title_state,
        title_attempt=int(doc.get("title_attempt", 0)),
        title_available_at=_ensure_utc(doc.get("title_available_at")),
        next_event_sequence=int(doc.get("next_event_sequence", 1)),
        last_activity_at=_ensure_utc(doc.get("last_activity_at")),
        archive_after=_ensure_utc(doc.get("archive_after")),
        closed_at=_ensure_utc(doc.get("closed_at")),
        claim_token=doc.get("claim_token"),
        claimed_by=doc.get("claimed_by"),
        lease_expires_at=_ensure_utc(doc.get("lease_expires_at")),
        created_at=_ensure_utc(doc.get("created_at")),
        updated_at=_ensure_utc(doc.get("updated_at")),
    )


def chat_message_to_document(msg: ChatMessage) -> dict[str, Any]:
    role_val = msg.role.value if isinstance(msg.role, MessageRole) else str(msg.role)
    actor_source_val = msg.actor_source.value if isinstance(msg.actor_source, ActorSource) else str(msg.actor_source)
    return {
        "_id": msg.id,
        "session_id": msg.session_id,
        "run_id": msg.run_id,
        "role": role_val,
        "actor_source": actor_source_val,
        "actor_id": msg.actor_id,
        "actor_display_name": msg.actor_display_name,
        "content": msg.content,
        "created_at": _ensure_utc(msg.created_at),
    }


def chat_message_from_document(doc: dict[str, Any]) -> ChatMessage:
    role_str = doc.get("role", "USER")
    role = MessageRole(role_str) if role_str in MessageRole._value2member_map_ else MessageRole.USER
    source_str = doc.get("actor_source", "WEB")
    source = ActorSource(source_str) if source_str in ActorSource._value2member_map_ else ActorSource.WEB
    return ChatMessage(
        id=doc["_id"],
        session_id=doc["session_id"],
        role=role,
        actor_source=source,
        actor_id=doc["actor_id"],
        content=doc["content"],
        created_at=_ensure_utc(doc["created_at"]),
        actor_display_name=doc.get("actor_display_name"),
        run_id=doc.get("run_id"),
    )


def chat_run_to_document(run: ChatRun) -> dict[str, Any]:
    state_val = run.state.value if isinstance(run.state, ChatRunState) else str(run.state)
    return {
        "_id": run.id,
        "session_id": run.session_id,
        "state": state_val,
        "claim_token": run.claim_token,
        "claimed_by": run.claimed_by,
        "lease_expires_at": _ensure_utc(run.lease_expires_at),
        "error_code": run.last_error_code,
        "started_at": _ensure_utc(run.started_at),
        "completed_at": _ensure_utc(run.completed_at),
        "created_at": _ensure_utc(run.started_at),
    }


def chat_run_from_document(doc: dict[str, Any]) -> ChatRun:
    state_str = doc.get("state", "RUNNING")
    state = ChatRunState(state_str) if state_str in ChatRunState._value2member_map_ else ChatRunState.RUNNING
    return ChatRun(
        id=doc["_id"],
        session_id=doc["session_id"],
        input_message_id=None,
        state=state,
        started_at=_ensure_utc(doc["started_at"]),
        lease_expires_at=_ensure_utc(doc["lease_expires_at"]),
        claim_token=doc["claim_token"],
        claimed_by=doc["claimed_by"],
        completed_at=_ensure_utc(doc.get("completed_at")),
        last_error_code=doc.get("error_code"),
    )


def chat_session_event_to_document(event: ChatSessionEvent) -> dict[str, Any]:
    source_val = event.actor_source.value if isinstance(event.actor_source, ActorSource) else str(event.actor_source or "SYSTEM")
    return {
        "_id": event.id,
        "session_id": event.session_id,
        "sequence": int(event.sequence),
        "event_type": event.event_type,
        "payload": dict(event.payload),
        "actor_source": source_val,
        "actor_id": event.actor_id or "system",
        "run_id": event.run_id,
        "created_at": _ensure_utc(event.created_at),
    }


def chat_session_event_from_document(doc: dict[str, Any]) -> ChatSessionEvent:
    source_str = doc.get("actor_source", "SYSTEM")
    source = ActorSource(source_str) if source_str in ActorSource._value2member_map_ else ActorSource.SYSTEM
    return ChatSessionEvent(
        id=doc["_id"],
        session_id=doc["session_id"],
        sequence=int(doc["sequence"]),
        event_type=doc["event_type"],
        payload=dict(doc.get("payload", {})),
        created_at=_ensure_utc(doc["created_at"]),
        run_id=doc.get("run_id"),
        actor_source=source,
        actor_id=doc.get("actor_id"),
    )


def chat_channel_binding_to_document(binding: ChatChannelBinding) -> dict[str, Any]:
    kind_val = binding.binding_kind.value if isinstance(binding.binding_kind, BindingKind) else str(binding.binding_kind)
    return {
        "_id": binding.id,
        "session_id": binding.session_id,
        "channel": binding.channel,
        "external_chat_id": str(binding.external_chat_id),
        "external_message_id": str(binding.external_message_id),
        "binding_kind": kind_val,
        "notification_thread_id": binding.notification_thread_id,
        "created_at": _ensure_utc(binding.created_at),
    }


def chat_channel_binding_from_document(doc: dict[str, Any]) -> ChatChannelBinding:
    kind_str = doc.get("binding_kind", "ALERT_NOTIFICATION")
    kind = BindingKind(kind_str) if kind_str in BindingKind._value2member_map_ else BindingKind.ALERT_NOTIFICATION
    return ChatChannelBinding(
        id=doc["_id"],
        session_id=doc["session_id"],
        channel=doc["channel"],
        external_chat_id=str(doc["external_chat_id"]),
        external_message_id=str(doc["external_message_id"]),
        binding_kind=kind,
        notification_thread_id=doc.get("notification_thread_id"),
        created_at=_ensure_utc(doc["created_at"]),
    )

