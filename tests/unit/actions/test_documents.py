"""Unit tests for actions document serialization and deserialization."""

from datetime import datetime, timedelta, timezone
import uuid
import pytest

from k8s_incident_agent.actions.documents import (
    action_approval_to_document,
    action_audit_to_document,
    action_execution_to_document,
    action_request_to_document,
    document_to_action_approval,
    document_to_action_execution,
    document_to_action_request,
)
from k8s_incident_agent.actions.domain import (
    ActionApproval,
    ActionExecution,
    ActionFailureCode,
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)


def test_action_request_document_roundtrip():
    now = datetime.now(timezone.utc)
    target = TargetRef(
        cluster="prod-cluster",
        namespace="default",
        resource_kind="Deployment",
        resource_name="frontend",
        resource_uid="uid-123",
    )
    request = ActionRequest.create(
        action_name="restart_deployment",
        action_version="v1",
        arguments={"replicas": 3},
        target=target,
        target_summary="Deployment/frontend in default",
        source=ActionProposalSource.RCA_REPORT,
        source_correlation_ids={"alert_id": "alert-1"},
        reason="high memory consumption",
        expected_impact="Brief downtime",
        risk=ActionRisk.MEDIUM,
        blast_radius="frontend pod",
        planned_verification="pod ready check",
        rollback_guidance="revert deployment",
        idempotency_key="idem-123",
    )

    doc = action_request_to_document(request)
    assert doc["_id"] == request.id
    assert doc["action_name"] == "restart_deployment"
    assert doc["target_resource_name"] == "frontend"
    assert doc["arguments"] == {"replicas": 3}

    restored = document_to_action_request(doc)
    assert restored.id == request.id
    assert restored.action_name == request.action_name
    assert restored.target.cluster == "prod-cluster"
    assert restored.arguments == {"replicas": 3}
    assert restored.fingerprint == request.fingerprint


def test_action_approval_document_roundtrip():
    now = datetime.now(timezone.utc)
    approval = ActionApproval(
        decision="approved",
        operator_id="op-admin",
        approval_reason="Looks safe to restart",
        decided_at=now,
        request_fingerprint="fp-123",
        expires_at=now + timedelta(minutes=10),
    )

    doc = action_approval_to_document("req-123", approval)
    assert doc["action_request_id"] == "req-123"
    assert doc["operator_id"] == "op-admin"
    assert doc["decision"] == "approved"

    restored = document_to_action_approval(doc)
    assert restored.operator_id == "op-admin"
    assert restored.decision == "approved"
    assert restored.approval_reason == "Looks safe to restart"


def test_action_execution_document_roundtrip():
    now = datetime.now(timezone.utc)
    execution = ActionExecution(
        attempts=1,
        executor="k8s-runner",
        claimed_at=now,
        started_at=now + timedelta(seconds=1),
        completed_at=now + timedelta(seconds=5),
        redacted_output={"stdout": "deployment restarted"},
        resource_version_before="100",
        resource_version_after="101",
        verification_evidence_refs=("pod-restarted",),
    )

    doc = action_execution_to_document("req-123", execution)
    assert doc["action_request_id"] == "req-123"
    assert doc["attempt"] == 1
    assert doc["executor"] == "k8s-runner"
    assert doc["redacted_output"] == {"stdout": "deployment restarted"}

    restored = document_to_action_execution(doc)
    assert restored.attempts == 1
    assert restored.executor == "k8s-runner"
    assert restored.redacted_output == {"stdout": "deployment restarted"}
    assert restored.resource_version_after == "101"
