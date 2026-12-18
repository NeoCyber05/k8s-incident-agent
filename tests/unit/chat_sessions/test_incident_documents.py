"""Unit tests for MongoDB document mapping for IncidentCase and IncidentAlert."""

from datetime import datetime, timezone
from k8s_incident_agent.chat_sessions.domain import (
    IncidentCase,
    IncidentAlert,
    IncidentStatus,
    ChatSession,
    SessionKind,
    SessionStatus,
    SessionScope,
    ScopeType,
    TitleSource,
    TitleState,
)
from k8s_incident_agent.chat_sessions.documents import (
    incident_to_document,
    incident_from_document,
    incident_alert_to_document,
    incident_alert_from_document,
    chat_session_to_document,
    chat_session_from_document,
)


def test_incident_document_roundtrip():
    now = datetime(2026, 10, 12, 10, 0, 0, tzinfo=timezone.utc)
    incident = IncidentCase(
        id="inc-123",
        correlation_key="app:order-service",
        title="order-service · HighCpuLoad",
        status=IncidentStatus.OPEN,
        primary_target_id="order-service",
        opened_at=now,
        recovery_started_at=None,
        close_after=None,
        closed_at=None,
        context_snapshot={"its": {"roles": {}}},
        created_at=now,
        updated_at=now,
        version=1,
        claim_token="claim-xyz",
        claimed_by="worker-1",
        lease_expires_at=None,
        last_operational_activity_at=now,
        activity_time_estimated=False,
    )

    doc = incident_to_document(incident)
    assert doc["_id"] == "inc-123"
    assert doc["correlation_key"] == "app:order-service"
    assert doc["status"] == "OPEN"
    assert doc["title"] == "order-service · HighCpuLoad"
    assert doc["primary_target_id"] == "order-service"
    assert doc["opened_at"] == now
    assert doc["context_snapshot"] == {"its": {"roles": {}}}

    restored = incident_from_document(doc)
    assert restored.id == incident.id
    assert restored.correlation_key == incident.correlation_key
    assert restored.title == incident.title
    assert restored.status == incident.status
    assert restored.primary_target_id == incident.primary_target_id
    assert restored.opened_at == incident.opened_at
    assert restored.recovery_started_at == incident.recovery_started_at
    assert restored.close_after == incident.close_after
    assert restored.closed_at == incident.closed_at
    assert restored.context_snapshot == incident.context_snapshot
    assert restored.version == incident.version
    assert restored.claim_token == incident.claim_token
    assert restored.claimed_by == incident.claimed_by
    assert restored.last_operational_activity_at == incident.last_operational_activity_at
    assert restored.activity_time_estimated == incident.activity_time_estimated


def test_incident_alert_document_roundtrip():
    now = datetime(2026, 10, 12, 10, 0, 0, tzinfo=timezone.utc)
    link = IncidentAlert(
        incident_id="inc-123",
        alert_id="alert-456",
        fingerprint_snapshot="fp-abc",
        alert_version_snapshot=2,
        correlation_rule="fingerprint",
        attached_at=now,
        resolved_at=None,
        last_seen_at=now,
    )

    doc = incident_alert_to_document(link)
    assert doc["_id"] == "inc-123:alert-456"
    assert doc["incident_id"] == "inc-123"
    assert doc["alert_id"] == "alert-456"
    assert doc["fingerprint"] == "fp-abc"
    assert doc["alert_version"] == 2
    assert doc["correlation_rule"] == "fingerprint"
    assert doc["attached_at"] == now
    assert doc["resolved_at"] is None
    assert doc["last_seen_at"] == now

    restored = incident_alert_from_document(doc)
    assert restored.incident_id == link.incident_id
    assert restored.alert_id == link.alert_id
    assert restored.fingerprint_snapshot == link.fingerprint_snapshot
    assert restored.alert_version_snapshot == link.alert_version_snapshot
    assert restored.correlation_rule == link.correlation_rule
    assert restored.attached_at == link.attached_at
    assert restored.resolved_at == link.resolved_at
    assert restored.last_seen_at == link.last_seen_at


def test_chat_session_document_roundtrip():
    now = datetime(2026, 10, 12, 10, 0, 0, tzinfo=timezone.utc)
    session = ChatSession(
        id="sess-123",
        kind=SessionKind.INCIDENT,
        status=SessionStatus.ACTIVE,
        incident_id="inc-123",
        title="Incident Chat",
        title_source=TitleSource.INCIDENT,
        scope=SessionScope(type=ScopeType.TARGET, target_id="order-service"),
        created_by_source="SYSTEM",
        created_by_actor_id="system",
        created_by_display_name="System",
        has_operator_activity=False,
        title_state=TitleState.READY,
        title_attempt=0,
        title_available_at=None,
        next_event_sequence=1,
        last_activity_at=now,
        archive_after=None,
        closed_at=None,
        claim_token=None,
        claimed_by=None,
        lease_expires_at=None,
        created_at=now,
        updated_at=now,
    )

    doc = chat_session_to_document(session)
    assert doc["_id"] == "sess-123"
    assert doc["kind"] == "INCIDENT"
    assert doc["incident_id"] == "inc-123"
    assert doc["scope_type"] == "TARGET"
    assert doc["target_id"] == "order-service"

    restored = chat_session_from_document(doc)
    assert restored.id == session.id
    assert restored.kind == session.kind
    assert restored.status == session.status
    assert restored.incident_id == session.incident_id
    assert restored.title == session.title
    assert restored.scope.type == ScopeType.TARGET
    assert restored.scope.target_id == "order-service"
