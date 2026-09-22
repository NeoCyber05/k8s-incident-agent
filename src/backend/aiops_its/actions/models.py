"""SQLAlchemy persistence mapping for the action control plane."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.actions.domain import (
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
from aiops_its.platform_kernel.database import Base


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


class ActionRequestModel(Base):
    __tablename__ = "action_request"
    __table_args__ = (
        Index("ix_action_request_claim", "state", "claimed_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(256), unique=True, nullable=False)
    action_name: Mapped[str] = mapped_column(String(128), nullable=False)
    action_version: Mapped[str] = mapped_column(String(32), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    target_cluster: Mapped[str] = mapped_column(String(128), nullable=False)
    target_namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    target_resource_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    target_resource_name: Mapped[str] = mapped_column(String(253), nullable=False)
    target_resource_uid: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_summary: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_correlation_ids: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False, default=dict)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    preconditions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    transitions: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False, default=list)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    expected_impact: Mapped[str] = mapped_column(Text, nullable=False)
    blast_radius: Mapped[str] = mapped_column(Text, nullable=False)
    planned_verification: Mapped[str] = mapped_column(Text, nullable=False)
    rollback_guidance: Mapped[str] = mapped_column(Text, nullable=False)
    risk: Mapped[str] = mapped_column(String(16), nullable=False)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @classmethod
    def from_domain(cls, request: ActionRequest) -> ActionRequestModel:
        return cls(id=request.id, **cls._values(request))

    def update_from_domain(self, request: ActionRequest) -> None:
        for key, value in self._values(request).items():
            setattr(self, key, value)

    @staticmethod
    def _values(request: ActionRequest) -> dict[str, Any]:
        return {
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
            "source_correlation_ids": _jsonable(request.source_correlation_ids),
            "arguments": _jsonable(request.arguments),
            "preconditions": _jsonable(request.preconditions),
            "transitions": _transition_payload(request),
            "reason": request.reason,
            "expected_impact": request.expected_impact,
            "blast_radius": request.blast_radius,
            "planned_verification": request.planned_verification,
            "rollback_guidance": request.rollback_guidance,
            "risk": request.risk.value,
            "failure_code": request.failure_code.value if request.failure_code else None,
            "created_at": request.created_at,
            "updated_at": request.updated_at,
            "expires_at": request.expires_at,
            "claimed_at": request.claimed_at,
        }

    def to_domain(
        self,
        *,
        approval: ActionApproval | None = None,
        execution: ActionExecution | None = None,
    ) -> ActionRequest:
        return ActionRequest(
            id=self.id,
            action_name=self.action_name,
            action_version=self.action_version,
            arguments=self.arguments or {},
            target=TargetRef(
                cluster=self.target_cluster,
                namespace=self.target_namespace,
                resource_kind=self.target_resource_kind,
                resource_name=self.target_resource_name,
                resource_uid=self.target_resource_uid,
            ),
            target_summary=self.target_summary,
            source=ActionProposalSource(self.source),
            source_correlation_ids=dict(self.source_correlation_ids or {}),
            reason=self.reason,
            expected_impact=self.expected_impact,
            risk=ActionRisk(self.risk),
            blast_radius=self.blast_radius,
            planned_verification=self.planned_verification,
            rollback_guidance=self.rollback_guidance,
            fingerprint=self.fingerprint,
            idempotency_key=self.idempotency_key,
            created_at=_aware(self.created_at),
            updated_at=_aware(self.updated_at),
            expires_at=_aware(self.expires_at),
            state=ActionState(self.state),
            transitions=_parse_transitions(self.transitions),
            lock_version=self.lock_version,
            preconditions=self.preconditions or {},
            approval=approval,
            execution=execution,
            failure_code=ActionFailureCode(self.failure_code) if self.failure_code else None,
            claimed_at=_aware(self.claimed_at),
        )


class ActionApprovalModel(Base):
    __tablename__ = "action_approval"

    action_request_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("action_request.id"), primary_key=True
    )
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @classmethod
    def from_domain(cls, request_id: str, approval: ActionApproval) -> ActionApprovalModel:
        reason = (
            approval.approval_reason
            if approval.decision == "approved"
            else approval.rejection_reason
        )
        return cls(
            action_request_id=request_id,
            actor_id=approval.operator_id,
            decision=approval.decision,
            reason=reason or "",
            fingerprint=approval.request_fingerprint,
            decided_at=approval.decided_at,
            expires_at=approval.expires_at,
        )

    def to_domain(self) -> ActionApproval:
        return ActionApproval(
            decision=self.decision,  # type: ignore[arg-type]
            operator_id=self.actor_id,
            approval_reason=self.reason if self.decision == "approved" else None,
            rejection_reason=self.reason if self.decision == "rejected" else None,
            decided_at=_aware(self.decided_at),
            request_fingerprint=self.fingerprint,
            expires_at=_aware(self.expires_at),
        )


class ActionExecutionModel(Base):
    __tablename__ = "action_execution"
    __table_args__ = (
        UniqueConstraint("action_request_id", "attempt", name="uq_action_execution_request_attempt"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    action_request_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("action_request.id"), nullable=False
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    executor: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    redacted_output: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_version_before: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resource_version_after: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verification_evidence: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    @classmethod
    def from_domain(cls, request_id: str, execution: ActionExecution) -> ActionExecutionModel:
        return cls(
            id=str(uuid.uuid4()),
            action_request_id=request_id,
            attempt=execution.attempts,
            claimed_at=execution.claimed_at,
            lease_expires_at=execution.lease_expires_at,
            worker_id=execution.worker_id,
            executor=execution.executor,
            started_at=execution.started_at,
            completed_at=execution.completed_at,
            redacted_output=(
                _jsonable(execution.redacted_output)
                if execution.redacted_output is not None
                else None
            ),
            failure_code=execution.failure_code.value if execution.failure_code else None,
            resource_version_before=execution.resource_version_before,
            resource_version_after=execution.resource_version_after,
            verification_evidence=list(execution.verification_evidence_refs),
        )

    def to_domain(self) -> ActionExecution:
        return ActionExecution(
            attempts=self.attempt,
            claimed_at=_aware(self.claimed_at),
            lease_expires_at=_aware(self.lease_expires_at),
            worker_id=self.worker_id,
            executor=self.executor,
            started_at=_aware(self.started_at),
            completed_at=_aware(self.completed_at),
            redacted_output=self.redacted_output,
            failure_code=ActionFailureCode(self.failure_code) if self.failure_code else None,
            resource_version_before=self.resource_version_before,
            resource_version_after=self.resource_version_after,
            verification_evidence_refs=tuple(self.verification_evidence or ()),
        )


class ActionAuditModel(Base):
    __tablename__ = "action_audit_event"
    __table_args__ = (
        Index(
            "ix_action_audit_event_request_sequence",
            "action_request_id",
            "sequence",
            unique=True,
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    action_request_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("action_request.id"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
