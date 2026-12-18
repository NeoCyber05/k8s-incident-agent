"""Domain and MongoDB schema compatibility tests.

Replaces legacy Alembic DDL migration tests with operational document schema
validation, migration-free evolution, and domain roundtrip persistence invariants.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import pytest

from k8s_incident_agent.mongo_collections import all_collection_specs
from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema
from k8s_incident_agent.rca.domain import RcaRun, RcaState, RcaReport
from k8s_incident_agent.rca.trace import TraceEvent, TraceEventKind, TraceEventStatus
from k8s_incident_agent.rca.documents import (
    rca_run_to_document,
    document_to_rca_run,
    report_to_document,
    document_to_report,
)
from k8s_incident_agent.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from k8s_incident_agent.actions.documents import (
    action_request_to_document,
    document_to_action_request,
)
from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
from k8s_incident_agent.alerts.documents import (
    alert_to_document,
    alert_from_document,
)
from k8s_incident_agent.chat_sessions.domain import (
    ChatSession,
    SessionKind,
    SessionStatus,
    SessionScope,
    ScopeType,
    ActorSource,
    ChatActor,
    TitleSource,
)
from k8s_incident_agent.chat_sessions.documents import (
    new_adhoc_session_document,
    chat_session_from_document,
)


def test_operational_collection_specs_integrity():
    """All operational collection specs must have unique names and required indexes."""
    specs = all_collection_specs()
    names = [s.name for s in specs]
    assert len(names) == len(set(names)), "Duplicate collection spec names detected"

    expected_collections = {
        "alerts",
        "chat_sessions",
        "chat_messages",
        "chat_runs",
        "chat_session_events",
        "chat_channel_bindings",
        "action_requests",
        "action_executions",
        "action_audit_events",
        "notification_attempts",
        "notification_threads",
        "telegram_chat_updates",
        "telegram_chat_messages",
        "telegram_tool_messages",
        "telegram_chat_targets",
        "rca_runs",
        "smart_monitor_snapshots",
        "outbox_events",
        "inbox_events",
        "lab_runs",
    }
    missing = expected_collections - set(names)
    assert not missing, f"Missing operational collections: {missing}"


def test_rca_trace_events_document_schema_compatibility():
    """RCA report documents support trace_events with backward compatibility."""
    now = datetime.now(timezone.utc)
    report = RcaReport(
        id="rep-compat-1",
        run_id="run-compat-1",
        summary="Test Root Cause",
        root_causes=[],
        suggested_actions=[],
        missing_data=[],
        overall_confidence=0.95,
        created_at=now,
        trace_events=[
            TraceEvent(
                id="ev-1",
                sequence=1,
                phase="evidence",
                kind=TraceEventKind.OBSERVATION,
                status=TraceEventStatus.COMPLETED,
                started_at=now,
                observation_summary="Metric elevated",
            )
        ],
    )
    doc = report_to_document(report)
    assert "trace_events" in doc
    assert len(doc["trace_events"]) == 1
    assert doc["trace_events"][0]["phase"] == "evidence"

    # Reconstructed report preserves trace_events
    reconstructed = document_to_report(doc)
    assert reconstructed.id == report.id
    assert len(reconstructed.trace_events) == 1
    assert reconstructed.trace_events[0].phase == "evidence"

    # Legacy document without trace_events defaults gracefully
    legacy_doc = dict(doc)
    del legacy_doc["trace_events"]
    reconstructed_legacy = document_to_report(legacy_doc)
    assert reconstructed_legacy.trace_events == []


def test_action_control_plane_document_schema_compatibility():
    """Action request documents serialize and deserialize without data loss."""
    now = datetime.now(timezone.utc)
    target = TargetRef(
        cluster="prod-cluster",
        namespace="default",
        resource_kind="Deployment",
        resource_name="billing-api",
    )
    req = ActionRequest(
        id="act-req-1",
        action_name="restart_pod",
        action_version="v1",
        arguments={"pod": "billing-api-xyz"},
        target=target,
        target_summary="billing-api pod",
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        source_correlation_ids={"chat_id": "c-1"},
        reason="oom killed",
        expected_impact="brief interruption",
        risk=ActionRisk.LOW,
        blast_radius="single replica",
        planned_verification="health check 200",
        rollback_guidance="revert deployment",
        fingerprint="fp-123",
        idempotency_key="idem-123",
        created_at=now,
        updated_at=now,
        expires_at=now,
        state=ActionState.PROPOSED,
    )
    doc = action_request_to_document(req)
    assert doc["_id"] == "act-req-1"
    assert doc["arguments"]["pod"] == "billing-api-xyz"

    reconstructed = document_to_action_request(doc)
    assert reconstructed.id == req.id
    assert reconstructed.arguments == req.arguments
    assert reconstructed.state == req.state


def test_durable_alert_work_queue_document_schema_compatibility():
    """Alert record and queue documents serialize and deserialize faithfully."""
    now = datetime.now(timezone.utc)
    alert = AlertRecord.raise_alert(
        fingerprint="fp-compat-1",
        alert_name="NodeMemoryPressure",
        service="k8s-node",
        environment="prod",
        severity="critical",
        starts_at=now,
    )
    doc = alert_to_document(alert)
    assert doc["_id"] == alert.id
    assert doc["fingerprint"] == "fp-compat-1"

    reconstructed = alert_from_document(doc)
    assert reconstructed.id == alert.id
    assert reconstructed.fingerprint == alert.fingerprint
    assert reconstructed.status == AlertStatus.FIRING


def test_chat_sessions_document_schema_compatibility():
    """Chat session documents support forward and backward compatibility."""
    doc = new_adhoc_session_document(session_id="chat-compat-1", owner_id="user-1")
    assert doc["_id"] == "chat-compat-1"
    assert doc["kind"] == SessionKind.ADHOC.value
    assert doc["incident_id"] is None

    session = chat_session_from_document(doc)
    assert session.id == "chat-compat-1"
    assert session.kind == SessionKind.ADHOC
    assert session.incident_id is None
