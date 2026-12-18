"""BSON document serialization and deserialization for action control plane."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from k8s_incident_agent.actions.domain import (
    ActionApproval,
    ActionExecution,
    ActionFailureCode,
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    ActionTransition,
    TargetRef,
    _jsonable,
)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def action_approval_to_document(request_id: str, approval: ActionApproval) -> dict[str, Any]:
    return {
        "action_request_id": request_id,
        "operator_id": approval.operator_id,
        "decision": approval.decision,
        "rejection_reason": approval.rejection_reason,
        "approval_reason": approval.approval_reason,
        "decided_at": ensure_utc(approval.decided_at),
        "request_fingerprint": approval.request_fingerprint,
        "expires_at": ensure_utc(approval.expires_at),
    }


def document_to_action_approval(doc: dict[str, Any]) -> ActionApproval:
    return ActionApproval(
        decision=doc["decision"],
        operator_id=doc["operator_id"],
        rejection_reason=doc.get("rejection_reason"),
        approval_reason=doc.get("approval_reason"),
        decided_at=ensure_utc(doc["decided_at"]),
        request_fingerprint=doc["request_fingerprint"],
        expires_at=ensure_utc(doc["expires_at"]),
    )


def action_request_to_document(request: ActionRequest) -> dict[str, Any]:
    transitions = [
        {"state": t.state.value, "at": ensure_utc(t.at)}
        for t in request.transitions
    ]
    doc: dict[str, Any] = {
        "_id": request.id,
        "idempotency_key": request.idempotency_key,
        "action_name": request.action_name,
        "action_version": request.action_version,
        "fingerprint": request.fingerprint,
        "state": request.state.value,
        "lock_version": request.lock_version,
        "target_cluster": request.target.cluster,
        "target_namespace": request.target.namespace,
        "target_resource_kind": request.target.resource_kind,
        "target_resource_name": request.target.resource_name,
        "target_resource_uid": request.target.resource_uid,
        "target_summary": request.target_summary,
        "source": request.source.value,
        "source_correlation_ids": _jsonable(dict(request.source_correlation_ids)),
        "arguments": _jsonable(dict(request.arguments)),
        "preconditions": _jsonable(dict(request.preconditions)),
        "transitions": transitions,
        "reason": request.reason,
        "expected_impact": request.expected_impact,
        "blast_radius": request.blast_radius,
        "planned_verification": request.planned_verification,
        "rollback_guidance": request.rollback_guidance,
        "risk": request.risk.value,
        "failure_code": request.failure_code.value if request.failure_code else None,
        "created_at": ensure_utc(request.created_at),
        "updated_at": ensure_utc(request.updated_at),
        "expires_at": ensure_utc(request.expires_at),
        "claimed_at": ensure_utc(request.claimed_at) if request.claimed_at else None,
        "approval": (
            action_approval_to_document(request.id, request.approval)
            if request.approval is not None
            else None
        ),
    }
    return doc


def document_to_action_request(
    doc: dict[str, Any],
    *,
    approval: ActionApproval | None = None,
    execution: ActionExecution | None = None,
) -> ActionRequest:
    raw_transitions = doc.get("transitions") or []
    transitions: list[ActionTransition] = []
    for item in raw_transitions:
        at = item["at"]
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        transitions.append(ActionTransition(state=ActionState(item["state"]), at=ensure_utc(at)))

    target = TargetRef(
        cluster=doc["target_cluster"],
        namespace=doc["target_namespace"],
        resource_kind=doc["target_resource_kind"],
        resource_name=doc["target_resource_name"],
        resource_uid=doc.get("target_resource_uid"),
    )

    resolved_approval = approval
    if resolved_approval is None and doc.get("approval"):
        resolved_approval = document_to_action_approval(doc["approval"])

    return ActionRequest(
        id=doc["_id"],
        action_name=doc["action_name"],
        action_version=doc["action_version"],
        arguments=doc.get("arguments") or {},
        target=target,
        target_summary=doc.get("target_summary") or "",
        source=ActionProposalSource(doc["source"]),
        source_correlation_ids=dict(doc.get("source_correlation_ids") or {}),
        reason=doc.get("reason") or "",
        expected_impact=doc.get("expected_impact") or "",
        risk=ActionRisk(doc["risk"]),
        blast_radius=doc.get("blast_radius") or "",
        planned_verification=doc.get("planned_verification") or "",
        rollback_guidance=doc.get("rollback_guidance") or "",
        fingerprint=doc["fingerprint"],
        idempotency_key=doc["idempotency_key"],
        created_at=ensure_utc(doc["created_at"]),
        updated_at=ensure_utc(doc["updated_at"]),
        expires_at=ensure_utc(doc["expires_at"]),
        state=ActionState(doc["state"]),
        transitions=transitions,
        lock_version=int(doc.get("lock_version", 0)),
        preconditions=doc.get("preconditions") or {},
        approval=resolved_approval,
        execution=execution,
        failure_code=ActionFailureCode(doc["failure_code"]) if doc.get("failure_code") else None,
        claimed_at=ensure_utc(doc.get("claimed_at")),
    )


def action_execution_to_document(request_id: str, execution: ActionExecution) -> dict[str, Any]:
    return {
        "_id": f"{request_id}:{execution.attempts}",
        "action_request_id": request_id,
        "attempt": execution.attempts,
        "claimed_at": ensure_utc(execution.claimed_at),
        "lease_expires_at": ensure_utc(execution.lease_expires_at),
        "worker_id": execution.worker_id,
        "executor": execution.executor,
        "started_at": ensure_utc(execution.started_at),
        "completed_at": ensure_utc(execution.completed_at),
        "redacted_output": _jsonable(dict(execution.redacted_output)) if execution.redacted_output is not None else None,
        "failure_code": execution.failure_code.value if execution.failure_code else None,
        "resource_version_before": execution.resource_version_before,
        "resource_version_after": execution.resource_version_after,
        "verification_evidence": list(execution.verification_evidence_refs),
    }


def document_to_action_execution(doc: dict[str, Any]) -> ActionExecution:
    return ActionExecution(
        attempts=int(doc["attempt"]),
        claimed_at=ensure_utc(doc.get("claimed_at")),
        lease_expires_at=ensure_utc(doc.get("lease_expires_at")),
        worker_id=doc.get("worker_id"),
        executor=doc["executor"],
        started_at=ensure_utc(doc.get("started_at")),
        completed_at=ensure_utc(doc.get("completed_at")),
        redacted_output=doc.get("redacted_output"),
        failure_code=ActionFailureCode(doc["failure_code"]) if doc.get("failure_code") else None,
        resource_version_before=doc.get("resource_version_before"),
        resource_version_after=doc.get("resource_version_after"),
        verification_evidence_refs=tuple(doc.get("verification_evidence") or ()),
    )


def action_audit_to_document(
    request_id: str,
    sequence: int,
    event_type: str,
    payload: dict[str, Any],
    created_at: datetime,
) -> dict[str, Any]:
    return {
        "_id": f"{request_id}:{sequence}",
        "action_request_id": request_id,
        "sequence": sequence,
        "event_type": event_type,
        "payload": _jsonable(payload),
        "created_at": ensure_utc(created_at),
    }
