from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
import pytest

from k8s_incident_agent.actions.domain import (
    APPROVAL_LIFETIME_SECONDS,
    ActionApproval,
    ActionDefinition,
    ActionExecution,
    ActionFailureCode,
    ActionMode,
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    InvalidActionTransition,
    TargetRef,
    canonical_fingerprint,
)

TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)

LEGAL_EDGES = (
    (ActionState.PROPOSED, ActionState.AWAITING_APPROVAL),
    (ActionState.PROPOSED, ActionState.POLICY_DENIED),
    (ActionState.AWAITING_APPROVAL, ActionState.APPROVED),
    (ActionState.AWAITING_APPROVAL, ActionState.REJECTED),
    (ActionState.AWAITING_APPROVAL, ActionState.EXPIRED),
    (ActionState.AWAITING_APPROVAL, ActionState.CANCELLED),
    (ActionState.APPROVED, ActionState.EXECUTING),
    (ActionState.APPROVED, ActionState.EXPIRED),
    (ActionState.APPROVED, ActionState.CANCELLED),
    (ActionState.EXECUTING, ActionState.VERIFYING),
    (ActionState.EXECUTING, ActionState.FAILED),
    (ActionState.VERIFYING, ActionState.SUCCEEDED),
    (ActionState.VERIFYING, ActionState.FAILED),
    (ActionState.VERIFYING, ActionState.INCONCLUSIVE),
)

ILLEGAL_SKIPS = (
    (ActionState.PROPOSED, ActionState.EXECUTING),
    (ActionState.PROPOSED, ActionState.APPROVED),
    (ActionState.PROPOSED, ActionState.SUCCEEDED),
    (ActionState.AWAITING_APPROVAL, ActionState.EXECUTING),
    (ActionState.APPROVED, ActionState.SUCCEEDED),
    (ActionState.APPROVED, ActionState.VERIFYING),
    (ActionState.EXECUTING, ActionState.SUCCEEDED),
    (ActionState.EXECUTING, ActionState.CANCELLED),
    (ActionState.VERIFYING, ActionState.EXECUTING),
)

TERMINAL_STATES = (
    ActionState.POLICY_DENIED,
    ActionState.REJECTED,
    ActionState.EXPIRED,
    ActionState.CANCELLED,
    ActionState.FAILED,
    ActionState.SUCCEEDED,
    ActionState.INCONCLUSIVE,
)

_STATE_PATHS: dict[ActionState, tuple[ActionState, ...]] = {
    ActionState.PROPOSED: (),
    ActionState.AWAITING_APPROVAL: (ActionState.AWAITING_APPROVAL,),
    ActionState.POLICY_DENIED: (ActionState.POLICY_DENIED,),
    ActionState.APPROVED: (ActionState.AWAITING_APPROVAL, ActionState.APPROVED),
    ActionState.REJECTED: (ActionState.AWAITING_APPROVAL, ActionState.REJECTED),
    ActionState.EXPIRED: (ActionState.AWAITING_APPROVAL, ActionState.EXPIRED),
    ActionState.CANCELLED: (ActionState.AWAITING_APPROVAL, ActionState.CANCELLED),
    ActionState.EXECUTING: (
        ActionState.AWAITING_APPROVAL,
        ActionState.APPROVED,
        ActionState.EXECUTING,
    ),
    ActionState.VERIFYING: (
        ActionState.AWAITING_APPROVAL,
        ActionState.APPROVED,
        ActionState.EXECUTING,
        ActionState.VERIFYING,
    ),
    ActionState.FAILED: (
        ActionState.AWAITING_APPROVAL,
        ActionState.APPROVED,
        ActionState.EXECUTING,
        ActionState.FAILED,
    ),
    ActionState.SUCCEEDED: (
        ActionState.AWAITING_APPROVAL,
        ActionState.APPROVED,
        ActionState.EXECUTING,
        ActionState.VERIFYING,
        ActionState.SUCCEEDED,
    ),
    ActionState.INCONCLUSIVE: (
        ActionState.AWAITING_APPROVAL,
        ActionState.APPROVED,
        ActionState.EXECUTING,
        ActionState.VERIFYING,
        ActionState.INCONCLUSIVE,
    ),
}


class _ScaleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    replicas: int


def make_request(
    *,
    state: ActionState = ActionState.PROPOSED,
    now: datetime | None = None,
    **values: Any,
) -> ActionRequest:
    timestamp = now or datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    request = ActionRequest.create(
        action_name=values.pop("action_name", "scale_workload"),
        action_version=values.pop("action_version", "1"),
        arguments=values.pop("arguments", {"replicas": 3, "name": "api"}),
        target=values.pop("target", TARGET),
        target_summary=values.pop("target_summary", "Deployment/api in payments"),
        source=values.pop("source", ActionProposalSource.ASSISTANT_CONVERSATION),
        source_correlation_ids=values.pop(
            "source_correlation_ids", {"conversation_id": "c-1"}
        ),
        reason=values.pop("reason", "restore checkout capacity"),
        expected_impact=values.pop("expected_impact", "increase replica count to 3"),
        risk=values.pop("risk", ActionRisk.MEDIUM),
        blast_radius=values.pop("blast_radius", "payments/api"),
        planned_verification=values.pop(
            "planned_verification", "observe ready replicas == 3"
        ),
        rollback_guidance=values.pop(
            "rollback_guidance", "scale back to previous replica count"
        ),
        idempotency_key=values.pop("idempotency_key", "chat:run-1:call-1"),
        preconditions=values.pop("preconditions", {"resource_version": "9"}),
        now=timestamp,
        **values,
    )
    for next_state in _STATE_PATHS[state]:
        request.transition_to(next_state, now=timestamp)
    return request


def make_definition(**values: Any) -> ActionDefinition:
    return ActionDefinition(
        name=values.pop("name", "scale_workload"),
        version=values.pop("version", "1"),
        arguments_schema=values.pop("arguments_schema", _ScaleArgs),
        mode=values.pop("mode", ActionMode.WRITE),
        risk=values.pop("risk", ActionRisk.MEDIUM),
        risk_explanation=values.pop(
            "risk_explanation", "Changing replica count affects availability."
        ),
        executor_kind=values.pop("executor_kind", "kubernetes"),
        required_capability=values.pop("required_capability", "kubernetes.apps.patch"),
        target_constraints=values.pop(
            "target_constraints", {"resource_kinds": ["Deployment"]}
        ),
        required_authorization_scope=values.pop(
            "required_authorization_scope", "actions:execute:scale_workload"
        ),
        preconditions=values.pop("preconditions", {"resource_version": True}),
        verification=values.pop("verification", {"kind": "replica_count"}),
        rollback_action=values.pop("rollback_action", "scale_workload"),
        **values,
    )


def make_approval(**values: Any) -> ActionApproval:
    decided_at = values.pop(
        "decided_at", datetime(2026, 9, 10, 12, 1, tzinfo=timezone.utc)
    )
    return ActionApproval(
        decision=values.pop("decision", ActionState.APPROVED.value),
        operator_id=values.pop("operator_id", "op-1"),
        rejection_reason=values.pop("rejection_reason", None),
        approval_reason=values.pop("approval_reason", "incident mitigation"),
        decided_at=decided_at,
        request_fingerprint=values.pop("request_fingerprint", "a" * 64),
        expires_at=values.pop(
            "expires_at", decided_at + timedelta(seconds=APPROVAL_LIFETIME_SECONDS)
        ),
        **values,
    )


def make_execution(**values: Any) -> ActionExecution:
    started_at = values.pop(
        "started_at", datetime(2026, 9, 10, 12, 2, tzinfo=timezone.utc)
    )
    return ActionExecution(
        attempts=values.pop("attempts", 1),
        claimed_at=values.pop("claimed_at", started_at),
        lease_expires_at=values.pop(
            "lease_expires_at", started_at + timedelta(seconds=30)
        ),
        worker_id=values.pop("worker_id", "worker-1"),
        executor=values.pop("executor", "kubernetes"),
        started_at=started_at,
        completed_at=values.pop("completed_at", None),
        redacted_output=values.pop("redacted_output", {"status": "ok"}),
        failure_code=values.pop("failure_code", None),
        resource_version_before=values.pop("resource_version_before", "9"),
        resource_version_after=values.pop("resource_version_after", None),
        verification_evidence_refs=values.pop("verification_evidence_refs", ()),
        **values,
    )


def _transition_state(item: Any) -> ActionState:
    raw = item.state if hasattr(item, "state") else item["state"]
    return raw if isinstance(raw, ActionState) else ActionState(raw)


def _transition_at(item: Any) -> datetime:
    at = item.at if hasattr(item, "at") else item["at"]
    if isinstance(at, datetime):
        return at
    parsed = datetime.fromisoformat(at)
    if parsed.tzinfo is None:
        raise AssertionError("transition at must be timezone-aware")
    return parsed


def test_fingerprint_is_stable_across_argument_order():
    left = canonical_fingerprint(
        "scale_workload",
        "1",
        TARGET,
        {"replicas": 3, "name": "api"},
        {"resource_version": "9"},
    )
    right = canonical_fingerprint(
        "scale_workload",
        "1",
        TARGET,
        {"name": "api", "replicas": 3},
        {"resource_version": "9"},
    )
    assert left == right


def test_fingerprint_is_stable_for_nested_key_order():
    left = canonical_fingerprint(
        "scale_workload",
        "1",
        TARGET,
        {"labels": {"b": 1, "a": 2}, "replicas": 3},
        {"check": {"z": True, "y": False}},
    )
    right = canonical_fingerprint(
        "scale_workload",
        "1",
        TARGET,
        {"replicas": 3, "labels": {"a": 2, "b": 1}},
        {"check": {"y": False, "z": True}},
    )
    assert left == right


def test_fingerprint_changes_when_name_version_target_arguments_or_preconditions_change():
    base = canonical_fingerprint(
        "scale_workload",
        "1",
        TARGET,
        {"replicas": 3},
        {"resource_version": "9"},
    )
    other_target = TargetRef(
        cluster="primary",
        namespace="payments",
        resource_kind="Deployment",
        resource_name="web",
    )
    assert base != canonical_fingerprint(
        "restart_workload", "1", TARGET, {"replicas": 3}, {"resource_version": "9"}
    )
    assert base != canonical_fingerprint(
        "scale_workload", "2", TARGET, {"replicas": 3}, {"resource_version": "9"}
    )
    assert base != canonical_fingerprint(
        "scale_workload", "1", other_target, {"replicas": 3}, {"resource_version": "9"}
    )
    assert base != canonical_fingerprint(
        "scale_workload", "1", TARGET, {"replicas": 4}, {"resource_version": "9"}
    )
    assert base != canonical_fingerprint(
        "scale_workload", "1", TARGET, {"replicas": 3}, {"resource_version": "10"}
    )
    assert len(base) == 64
    int(base, 16)


def test_target_ref_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        TargetRef(
            cluster="primary",
            namespace="payments",
            resource_kind="Deployment",
            resource_name="api",
            secret="x",
        )


@pytest.mark.parametrize(
    "field", ["cluster", "namespace", "resource_kind", "resource_name"]
)
def test_target_ref_rejects_empty_strings(field: str):
    values = {
        "cluster": "primary",
        "namespace": "payments",
        "resource_kind": "Deployment",
        "resource_name": "api",
    }
    values[field] = ""
    with pytest.raises(ValidationError):
        TargetRef(**values)


def test_target_ref_is_frozen():
    with pytest.raises(ValidationError):
        TARGET.cluster = "other"


def test_write_request_requires_approval_before_execution():
    request = make_request(state=ActionState.AWAITING_APPROVAL)
    with pytest.raises(InvalidActionTransition):
        request.transition_to(ActionState.EXECUTING)
    request.transition_to(ActionState.APPROVED)
    request.transition_to(ActionState.EXECUTING)
    assert request.state is ActionState.EXECUTING


def test_terminal_request_cannot_reopen():
    request = make_request(state=ActionState.REJECTED)
    with pytest.raises(InvalidActionTransition):
        request.transition_to(ActionState.AWAITING_APPROVAL)


@pytest.mark.parametrize(("start", "dest"), LEGAL_EDGES)
def test_legal_transition(start: ActionState, dest: ActionState):
    request = make_request(state=start)
    request.transition_to(dest)
    assert request.state is dest


@pytest.mark.parametrize(("start", "dest"), ILLEGAL_SKIPS)
def test_illegal_skip_is_rejected(start: ActionState, dest: ActionState):
    request = make_request(state=start)
    with pytest.raises(InvalidActionTransition):
        request.transition_to(dest)
    assert request.state is start


@pytest.mark.parametrize("terminal", TERMINAL_STATES)
def test_every_terminal_cannot_reopen(terminal: ActionState):
    request = make_request(state=terminal)
    for dest in (ActionState.PROPOSED, ActionState.AWAITING_APPROVAL, terminal):
        with pytest.raises(InvalidActionTransition):
            request.transition_to(dest)
    assert request.state is terminal


def test_action_request_is_mutable_via_transition_to():
    request = make_request(state=ActionState.PROPOSED)
    request.transition_to(ActionState.AWAITING_APPROVAL)
    assert request.state is ActionState.AWAITING_APPROVAL


def test_lock_version_increments_on_successful_state_change():
    request = make_request(state=ActionState.PROPOSED)
    initial = request.lock_version
    request.transition_to(ActionState.AWAITING_APPROVAL)
    assert request.lock_version == initial + 1
    with pytest.raises(InvalidActionTransition):
        request.transition_to(ActionState.EXECUTING)
    assert request.lock_version == initial + 1


def test_transitions_recorded_with_timezone_aware_utc_at():
    now = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    request = make_request(state=ActionState.PROPOSED, now=now)
    request.transition_to(ActionState.AWAITING_APPROVAL, now=now)
    last = request.transitions[-1]
    assert _transition_state(last) is ActionState.AWAITING_APPROVAL
    at = _transition_at(last)
    assert at == now
    assert at.tzinfo is not None
    assert at.utcoffset() == timedelta(0)


def test_create_sets_canonical_fingerprint_and_approval_lifetime():
    now = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    request = make_request(
        arguments={"replicas": 3, "name": "api"},
        preconditions={"resource_version": "9"},
        now=now,
    )
    assert request.state is ActionState.PROPOSED
    assert request.lock_version == 0
    assert request.expires_at == now + timedelta(seconds=APPROVAL_LIFETIME_SECONDS)
    assert APPROVAL_LIFETIME_SECONDS == 600
    assert request.fingerprint == canonical_fingerprint(
        request.action_name,
        request.action_version,
        request.target,
        request.arguments,
        request.preconditions,
    )


def test_action_definition_approval_and_execution_are_frozen():
    definition = make_definition()
    approval = make_approval()
    execution = make_execution()
    with pytest.raises(ValidationError):
        definition.name = "other"
    with pytest.raises(ValidationError):
        approval.operator_id = "op-2"
    with pytest.raises(ValidationError):
        execution.attempts = 99
    assert definition.arguments_schema is _ScaleArgs
    assert definition.mode is ActionMode.WRITE
    assert definition.risk is ActionRisk.MEDIUM


def test_frozen_records_reject_unknown_fields():
    with pytest.raises(ValidationError):
        make_definition(secret="x")
    with pytest.raises(ValidationError):
        make_approval(secret="x")
    with pytest.raises(ValidationError):
        make_execution(secret="x")


def test_enum_wire_values_match_design():
    assert ActionMode.READ.value == "read"
    assert ActionMode.WRITE.value == "write"
    assert ActionRisk.LOW.value == "low"
    assert ActionRisk.MEDIUM.value == "medium"
    assert ActionRisk.HIGH.value == "high"
    assert {state.value for state in ActionState} == {
        "proposed",
        "awaiting_approval",
        "approved",
        "executing",
        "verifying",
        "succeeded",
        "failed",
        "inconclusive",
        "rejected",
        "expired",
        "cancelled",
        "policy_denied",
    }
    assert {code.value for code in ActionFailureCode} == {
        "POLICY_DENIED",
        "APPROVAL_EXPIRED",
        "APPROVAL_REPLAYED",
        "PAYLOAD_CHANGED",
        "TARGET_CHANGED",
        "TARGET_NOT_FOUND",
        "EXECUTOR_UNAVAILABLE",
        "EXECUTION_TIMEOUT",
        "EXECUTION_FAILED",
        "VERIFICATION_FAILED",
        "VERIFICATION_INCONCLUSIVE",
    }


def test_action_definition_maps_cannot_be_mutated_in_place():
    definition = make_definition()
    with pytest.raises(TypeError):
        definition.target_constraints["hack"] = True
    with pytest.raises(TypeError):
        definition.preconditions["hack"] = True
    with pytest.raises(TypeError):
        definition.verification["kind"] = "other"


def test_action_execution_output_cannot_be_mutated_in_place():
    execution = make_execution()
    assert execution.redacted_output is not None
    with pytest.raises(TypeError):
        execution.redacted_output["secret"] = "x"


def test_create_deep_copies_and_freezes_payload_maps():
    labels = {"a": 1}
    args = {"replicas": 3, "labels": labels}
    pre = {"resource_version": "9", "nested": {"x": 1}}
    request = make_request(arguments=args, preconditions=pre)
    labels["a"] = 99
    args["replicas"] = 4
    pre["nested"]["x"] = 2
    assert request.arguments["replicas"] == 3
    assert request.arguments["labels"]["a"] == 1
    assert request.preconditions["nested"]["x"] == 1
    with pytest.raises(TypeError):
        request.arguments["replicas"] = 5
    with pytest.raises(TypeError):
        request.preconditions["resource_version"] = "10"
    assert request.fingerprint == canonical_fingerprint(
        request.action_name,
        request.action_version,
        request.target,
        request.arguments,
        request.preconditions,
    )


def test_fingerprint_accepts_mapping_proxy_inputs():
    args = {"replicas": 3, "name": "api"}
    pre = {"resource_version": "9", "nested": {"x": 1}}
    left = canonical_fingerprint("scale_workload", "1", TARGET, args, pre)
    right = canonical_fingerprint(
        "scale_workload",
        "1",
        TARGET,
        MappingProxyType(args),
        MappingProxyType({"resource_version": "9", "nested": MappingProxyType({"x": 1})}),
    )
    assert left == right


@pytest.mark.parametrize(
    "state",
    [ActionState.REJECTED, ActionState.FAILED, ActionState.SUCCEEDED],
)
def test_make_request_walks_legal_path_for_requested_state(state: ActionState):
    request = make_request(state=state)
    states = [_transition_state(item) for item in request.transitions]
    assert request.state is state
    assert _transition_state(request.transitions[-1]) is state
    assert request.lock_version >= 1
    assert request.lock_version == len(request.transitions) - 1
    assert ActionState.PROPOSED in states
    if state is not ActionState.POLICY_DENIED:
        assert ActionState.AWAITING_APPROVAL in states


def test_create_rejects_naive_now():
    with pytest.raises(ValueError):
        make_request(now=datetime(2026, 9, 10, 12, 0))


def test_transition_to_rejects_naive_now():
    request = make_request()
    with pytest.raises(ValueError):
        request.transition_to(
            ActionState.AWAITING_APPROVAL, now=datetime(2026, 9, 10, 12, 1)
        )


def test_action_request_constructor_rejects_naive_timestamps():
    aware = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        ActionRequest(
            id="r-1",
            action_name="scale_workload",
            action_version="1",
            arguments={"replicas": 3},
            target=TARGET,
            target_summary="Deployment/api in payments",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"conversation_id": "c-1"},
            reason="restore checkout capacity",
            expected_impact="increase replica count to 3",
            risk=ActionRisk.MEDIUM,
            blast_radius="payments/api",
            planned_verification="observe ready replicas == 3",
            rollback_guidance="scale back to previous replica count",
            fingerprint="a" * 64,
            idempotency_key="chat:run-1:call-1",
            created_at=datetime(2026, 9, 10, 12, 0),
            updated_at=aware,
            expires_at=aware,
            state=ActionState.PROPOSED,
        )


def test_action_approval_decision_must_be_approved_or_rejected():
    with pytest.raises(ValidationError):
        make_approval(decision="maybe")
