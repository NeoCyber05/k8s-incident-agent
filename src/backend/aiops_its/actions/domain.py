"""Immutable action definitions, requests, approvals, and state transitions."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
import hashlib
import json
from types import MappingProxyType
from typing import Any, Literal, Mapping
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


APPROVAL_LIFETIME_SECONDS = 600


class ActionMode(str, Enum):
    READ = "read"
    WRITE = "write"


class ActionRisk(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ActionState(str, Enum):
    PROPOSED = "proposed"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    POLICY_DENIED = "policy_denied"


class ActionFailureCode(str, Enum):
    POLICY_DENIED = "POLICY_DENIED"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    APPROVAL_REPLAYED = "APPROVAL_REPLAYED"
    PAYLOAD_CHANGED = "PAYLOAD_CHANGED"
    TARGET_CHANGED = "TARGET_CHANGED"
    TARGET_NOT_FOUND = "TARGET_NOT_FOUND"
    EXECUTOR_UNAVAILABLE = "EXECUTOR_UNAVAILABLE"
    EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    VERIFICATION_INCONCLUSIVE = "VERIFICATION_INCONCLUSIVE"


class ActionProposalSource(str, Enum):
    ASSISTANT_CONVERSATION = "assistant_conversation"
    RCA_REPORT = "rca_report"
    BENCHMARK_SESSION = "benchmark_session"


class InvalidActionTransition(ValueError):
    pass


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: _freeze_value(item) for key, item in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze_value(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze_value(item) for item in value)
    return deepcopy(value)


def _freeze_mapping(value: Mapping[str, Any] | None) -> MappingProxyType[str, Any]:
    return MappingProxyType(
        {key: _freeze_value(item) for key, item in dict(value or {}).items()}
    )


def _require_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class TargetRef(_FrozenModel):
    cluster: str = Field(min_length=1, max_length=128)
    namespace: str = Field(min_length=1, max_length=128)
    resource_kind: str = Field(min_length=1, max_length=64)
    resource_name: str = Field(min_length=1, max_length=253)
    resource_uid: str | None = Field(default=None, max_length=128)


class ActionTransition(_FrozenModel):
    state: ActionState
    at: datetime

    @field_validator("at")
    @classmethod
    def _aware_timestamp(cls, value: datetime) -> datetime:
        return _require_aware_utc(value)


class ActionDefinition(_FrozenModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True
    )

    name: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=32)
    arguments_schema: type[BaseModel]
    mode: ActionMode
    risk: ActionRisk
    risk_explanation: str = Field(min_length=1)
    executor_kind: str = Field(min_length=1, max_length=64)
    required_capability: str = Field(min_length=1, max_length=128)
    target_constraints: Mapping[str, Any] = Field(default_factory=dict)
    required_authorization_scope: str = Field(min_length=1, max_length=128)
    preconditions: Mapping[str, Any] = Field(default_factory=dict)
    verification: Mapping[str, Any]
    rollback_action: str | None = Field(default=None, max_length=128)

    @field_validator("target_constraints", "preconditions", "verification", mode="after")
    @classmethod
    def _freeze_maps(cls, value: Mapping[str, Any]) -> MappingProxyType[str, Any]:
        return _freeze_mapping(value)


class ActionApproval(_FrozenModel):
    decision: Literal["approved", "rejected"]
    operator_id: str = Field(min_length=1, max_length=128)
    rejection_reason: str | None = Field(default=None, max_length=512)
    approval_reason: str | None = Field(default=None, max_length=512)
    decided_at: datetime
    request_fingerprint: str = Field(min_length=1, max_length=128)
    expires_at: datetime

    @field_validator("decided_at", "expires_at")
    @classmethod
    def _aware_timestamp(cls, value: datetime) -> datetime:
        return _require_aware_utc(value)


class ActionExecution(_FrozenModel):
    attempts: int = Field(ge=0)
    claimed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    worker_id: str | None = Field(default=None, max_length=128)
    executor: str = Field(min_length=1, max_length=64)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    redacted_output: Mapping[str, Any] | None = None
    failure_code: ActionFailureCode | None = None
    resource_version_before: str | None = Field(default=None, max_length=128)
    resource_version_after: str | None = Field(default=None, max_length=128)
    verification_evidence_refs: tuple[str, ...] = ()

    @field_validator("claimed_at", "lease_expires_at", "started_at", "completed_at")
    @classmethod
    def _aware_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return value
        return _require_aware_utc(value)

    @field_validator("redacted_output", mode="after")
    @classmethod
    def _freeze_output(
        cls, value: Mapping[str, Any] | None
    ) -> MappingProxyType[str, Any] | None:
        if value is None:
            return None
        return _freeze_mapping(value)


_NEXT_STATES: dict[ActionState, set[ActionState]] = {
    ActionState.PROPOSED: {ActionState.AWAITING_APPROVAL, ActionState.POLICY_DENIED},
    ActionState.AWAITING_APPROVAL: {
        ActionState.APPROVED,
        ActionState.REJECTED,
        ActionState.EXPIRED,
        ActionState.CANCELLED,
    },
    ActionState.APPROVED: {
        ActionState.EXECUTING,
        ActionState.EXPIRED,
        ActionState.CANCELLED,
    },
    ActionState.EXECUTING: {ActionState.VERIFYING, ActionState.FAILED},
    ActionState.VERIFYING: {
        ActionState.SUCCEEDED,
        ActionState.FAILED,
        ActionState.INCONCLUSIVE,
    },
}


def canonical_fingerprint(
    name: str,
    version: str,
    target: TargetRef,
    arguments: Mapping[str, Any],
    preconditions: Mapping[str, Any],
) -> str:
    body = {
        "name": name,
        "version": version,
        "target": target.model_dump(mode="json"),
        "arguments": _jsonable(arguments),
        "preconditions": _jsonable(preconditions),
    }
    encoded = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _aware_utc(now: datetime | None = None) -> datetime:
    return _require_aware_utc(now or datetime.now(timezone.utc))


@dataclass
class ActionRequest:
    id: str
    action_name: str
    action_version: str
    arguments: Mapping[str, Any]
    target: TargetRef
    target_summary: str
    source: ActionProposalSource
    source_correlation_ids: dict[str, str]
    reason: str
    expected_impact: str
    risk: ActionRisk
    blast_radius: str
    planned_verification: str
    rollback_guidance: str
    fingerprint: str
    idempotency_key: str
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    state: ActionState
    transitions: list[ActionTransition] = field(default_factory=list)
    lock_version: int = 0
    preconditions: Mapping[str, Any] = field(default_factory=dict)
    approval: ActionApproval | None = None
    execution: ActionExecution | None = None
    failure_code: ActionFailureCode | None = None
    claimed_at: datetime | None = None

    def __post_init__(self) -> None:
        self.arguments = _freeze_mapping(self.arguments)
        self.preconditions = _freeze_mapping(self.preconditions)
        for name in ("created_at", "updated_at", "expires_at", "claimed_at"):
            value = getattr(self, name)
            if value is None:
                continue
            if not isinstance(value, datetime):
                raise ValueError("timestamp must be timezone-aware")
            setattr(self, name, _require_aware_utc(value))

    @classmethod
    def create(
        cls,
        *,
        action_name: str,
        action_version: str,
        arguments: Mapping[str, Any],
        target: TargetRef,
        target_summary: str,
        source: ActionProposalSource,
        source_correlation_ids: Mapping[str, str],
        reason: str,
        expected_impact: str,
        risk: ActionRisk,
        blast_radius: str,
        planned_verification: str,
        rollback_guidance: str,
        idempotency_key: str,
        preconditions: Mapping[str, Any] | None = None,
        now: datetime | None = None,
        request_id: str | None = None,
    ) -> ActionRequest:
        timestamp = _aware_utc(now)
        canonical_arguments = dict(arguments)
        canonical_preconditions = dict(preconditions or {})
        return cls(
            id=request_id or str(uuid.uuid4()),
            action_name=action_name,
            action_version=action_version,
            arguments=canonical_arguments,
            target=target,
            target_summary=target_summary,
            source=source,
            source_correlation_ids=dict(source_correlation_ids),
            reason=reason,
            expected_impact=expected_impact,
            risk=risk,
            blast_radius=blast_radius,
            planned_verification=planned_verification,
            rollback_guidance=rollback_guidance,
            fingerprint=canonical_fingerprint(
                action_name,
                action_version,
                target,
                canonical_arguments,
                canonical_preconditions,
            ),
            idempotency_key=idempotency_key,
            created_at=timestamp,
            updated_at=timestamp,
            expires_at=timestamp + timedelta(seconds=APPROVAL_LIFETIME_SECONDS),
            state=ActionState.PROPOSED,
            transitions=[ActionTransition(state=ActionState.PROPOSED, at=timestamp)],
            lock_version=0,
            preconditions=canonical_preconditions,
        )

    def transition_to(self, state: ActionState, now: datetime | None = None) -> None:
        allowed = _NEXT_STATES.get(self.state, set())
        if state not in allowed:
            raise InvalidActionTransition(
                f"cannot transition from {self.state.value} to {state.value}"
            )
        timestamp = _aware_utc(now)
        self.state = state
        self.updated_at = timestamp
        self.transitions.append(ActionTransition(state=state, at=timestamp))
        self.lock_version += 1
