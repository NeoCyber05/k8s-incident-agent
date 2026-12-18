"""Pure domain-compatible dataclass mappings for the action control plane (SQL-free)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
import uuid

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


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _transition_payload(request: ActionRequest) -> list[dict[str, str]]:
    return [{"state": item.state.value, "at": item.at.isoformat()} for item in request.transitions]


def _parse_transitions(raw: list[dict[str, Any]] | None) -> list[ActionTransition]:
    transitions: list[ActionTransition] = []
    for item in raw or []:
        at = item["at"]
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        transitions.append(ActionTransition(state=ActionState(item["state"]), at=_aware(at)))
    return transitions


@dataclass
class ActionRequestModel:
    id: str
    idempotency_key: str
    action_name: str
    action_version: str
    fingerprint: str
    state: str
    proposal_source: str
    proposal_incident_id: str | None
    proposal_alert_id: str | None
    proposal_run_id: str | None
    proposal_confidence: float | None
    proposal_suggested_at: datetime
    proposal_rationale: str | None
    target_kind: str
    target_identifier: str
    target_namespace: str | None
    parameters: dict[str, Any]
    risk: str
    requires_approval: bool
    description: str
    transitions: list[dict[str, str]]
    timeout_seconds: int
    created_at: datetime
    updated_at: datetime
    claimed_at: datetime | None = None
    claimed_by: str | None = None
    claim_token: str | None = None
    claim_expires_at: datetime | None = None

    @classmethod
    def from_domain(cls, request: ActionRequest) -> ActionRequestModel:
        return cls(
            id=request.id,
            idempotency_key=request.idempotency_key,
            action_name=request.action_name,
            action_version=request.action_version,
            fingerprint=request.fingerprint,
            state=request.state.value,
            proposal_source=request.proposal.source.value,
            proposal_incident_id=request.proposal.incident_id,
            proposal_alert_id=request.proposal.alert_id,
            proposal_run_id=request.proposal.run_id,
            proposal_confidence=request.proposal.confidence,
            proposal_suggested_at=_aware(request.proposal.suggested_at) or datetime.now(timezone.utc),
            proposal_rationale=request.proposal.rationale,
            target_kind=request.target.kind,
            target_identifier=request.target.identifier,
            target_namespace=request.target.namespace,
            parameters=_jsonable(request.parameters),
            risk=request.risk.value,
            requires_approval=request.requires_approval,
            description=request.description,
            transitions=_transition_payload(request),
            timeout_seconds=request.timeout_seconds,
            created_at=_aware(request.created_at) or datetime.now(timezone.utc),
            updated_at=_aware(request.updated_at) or datetime.now(timezone.utc),
            claimed_at=_aware(request.claimed_at),
            claimed_by=request.claimed_by,
            claim_token=request.claim_token,
            claim_expires_at=_aware(request.claim_expires_at),
        )

    def to_domain(self) -> ActionRequest:
        from k8s_incident_agent.actions.domain import ActionProposal
        return ActionRequest(
            id=self.id,
            idempotency_key=self.idempotency_key,
            action_name=self.action_name,
            action_version=self.action_version,
            fingerprint=self.fingerprint,
            state=ActionState(self.state),
            proposal=ActionProposal(
                source=ActionProposalSource(self.proposal_source),
                incident_id=self.proposal_incident_id,
                alert_id=self.proposal_alert_id,
                run_id=self.proposal_run_id,
                confidence=self.proposal_confidence,
                suggested_at=_aware(self.proposal_suggested_at) or datetime.now(timezone.utc),
                rationale=self.proposal_rationale,
            ),
            target=TargetRef(
                kind=self.target_kind,
                identifier=self.target_identifier,
                namespace=self.target_namespace,
            ),
            parameters=self.parameters or {},
            risk=ActionRisk(self.risk),
            requires_approval=self.requires_approval,
            description=self.description,
            transitions=_parse_transitions(self.transitions),
            timeout_seconds=self.timeout_seconds,
            created_at=_aware(self.created_at) or datetime.now(timezone.utc),
            updated_at=_aware(self.updated_at) or datetime.now(timezone.utc),
            claimed_at=_aware(self.claimed_at),
            claimed_by=self.claimed_by,
            claim_token=self.claim_token,
            claim_expires_at=_aware(self.claim_expires_at),
        )


@dataclass
class ActionApprovalModel:
    id: str
    action_request_id: str
    approved: bool
    decided_by: str
    decided_at: datetime
    reason: str | None = None

    @classmethod
    def from_domain(cls, approval: ActionApproval) -> ActionApprovalModel:
        return cls(
            id=str(uuid.uuid4()),
            action_request_id=approval.action_request_id,
            approved=approval.approved,
            decided_by=approval.decided_by,
            decided_at=_aware(approval.decided_at) or datetime.now(timezone.utc),
            reason=approval.reason,
        )

    def to_domain(self) -> ActionApproval:
        return ActionApproval(
            action_request_id=self.action_request_id,
            approved=self.approved,
            decided_by=self.decided_by,
            decided_at=_aware(self.decided_at) or datetime.now(timezone.utc),
            reason=self.reason,
        )


@dataclass
class ActionExecutionModel:
    id: str
    action_request_id: str
    attempt: int
    started_at: datetime
    finished_at: datetime | None = None
    output_payload: dict[str, Any] = field(default_factory=dict)
    failure_code: str | None = None
    failure_reason: str | None = None

    @classmethod
    def from_domain(cls, execution: ActionExecution) -> ActionExecutionModel:
        return cls(
            id=str(uuid.uuid4()),
            action_request_id=execution.action_request_id,
            attempt=execution.attempt,
            started_at=_aware(execution.started_at) or datetime.now(timezone.utc),
            finished_at=_aware(execution.finished_at),
            output_payload=_jsonable(execution.output_payload),
            failure_code=execution.failure_code.value if execution.failure_code else None,
            failure_reason=execution.failure_reason,
        )

    def to_domain(self) -> ActionExecution:
        return ActionExecution(
            action_request_id=self.action_request_id,
            attempt=self.attempt,
            started_at=_aware(self.started_at) or datetime.now(timezone.utc),
            finished_at=_aware(self.finished_at),
            output_payload=self.output_payload or {},
            failure_code=ActionFailureCode(self.failure_code) if self.failure_code else None,
            failure_reason=self.failure_reason,
        )


@dataclass
class ActionAuditModel:
    id: str
    action_request_id: str
    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
