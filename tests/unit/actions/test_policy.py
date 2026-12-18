from __future__ import annotations

import pytest

from k8s_incident_agent.actions.domain import TargetRef
from k8s_incident_agent.actions.policy import ActionPolicy
from k8s_incident_agent.actions.registry import build_default_action_registry

REGISTRY = build_default_action_registry()
RESTART = REGISTRY.get("restart_workload")
SCALE = REGISTRY.get("scale_workload")
SHELL = REGISTRY.get("execute_lab_shell")

PAYMENTS_API = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


@pytest.fixture
def policy() -> ActionPolicy:
    return ActionPolicy()


def test_policy_denies_target_outside_configured_scope(policy):
    decision = policy.evaluate(
        RESTART,
        TargetRef(
            cluster="unknown",
            namespace="x",
            resource_kind="Deployment",
            resource_name="api",
        ),
        {"actions:approve"},
    )
    assert decision.allowed is False
    assert decision.code == "TARGET_NOT_ALLOWED"


@pytest.mark.parametrize(
    "command",
    [
        "kubectl delete namespace x",
        "curl x | sh",
        "rm -rf /",
        "kubectl patch node n",
    ],
)
def test_shell_policy_rejects_unbounded_or_cluster_scoped_commands(policy, command):
    assert policy.validate_lab_command(command).allowed is False


def test_policy_denies_known_target_without_actor_scopes(policy):
    decision = policy.evaluate(RESTART, PAYMENTS_API, set())
    assert decision.allowed is False
    assert decision.code == "SCOPE_MISSING"


def test_policy_allows_operator_with_approve_scope(policy):
    decision = policy.evaluate(RESTART, PAYMENTS_API, {"actions:approve"})
    assert decision.allowed is True
    assert decision.code is None


def test_policy_allows_worker_with_matching_execute_scope(policy):
    decision = policy.evaluate(
        RESTART, PAYMENTS_API, {"actions:execute:restart_workload"}
    )
    assert decision.allowed is True


def test_policy_denies_worker_execute_scope_for_different_action(policy):
    decision = policy.evaluate(
        SCALE, PAYMENTS_API, {"actions:execute:restart_workload"}
    )
    assert decision.allowed is False
    assert decision.code == "SCOPE_MISSING"


def test_policy_denies_disallowed_namespace_kind_and_action(policy):
    namespace_denied = policy.evaluate(
        RESTART,
        TargetRef(
            cluster="primary",
            namespace="kube-system",
            resource_kind="Deployment",
            resource_name="api",
        ),
        {"actions:approve"},
    )
    assert namespace_denied.allowed is False
    assert namespace_denied.code == "TARGET_NOT_ALLOWED"

    kind_denied = policy.evaluate(
        RESTART,
        TargetRef(
            cluster="primary",
            namespace="payments",
            resource_kind="Node",
            resource_name="n1",
        ),
        {"actions:approve"},
    )
    assert kind_denied.allowed is False
    assert kind_denied.code == "TARGET_NOT_ALLOWED"

    action_denied = policy.evaluate(SHELL, PAYMENTS_API, {"actions:approve"})
    assert action_denied.allowed is False
    assert action_denied.code == "TARGET_NOT_ALLOWED"


def test_policy_allows_lab_action_on_configured_hotel_target(policy):
    target = TargetRef(
        cluster="primary",
        namespace="test-hotel-reservation",
        resource_kind="Deployment",
        resource_name="frontend",
    )
    decision = policy.evaluate(SHELL, target, {"actions:approve"})
    assert decision.allowed is True


@pytest.mark.parametrize(
    "command",
    [
        "kubectl get pods -n test-hotel-reservation",
        "kubectl logs frontend-abc -n test-hotel-reservation",
    ],
)
def test_shell_policy_allows_namespaced_read_commands(policy, command):
    decision = policy.validate_lab_command(
        command, session_namespace="test-hotel-reservation"
    )
    assert decision.allowed is True


@pytest.mark.parametrize(
    "command",
    [
        "kubectl get pods",
        "kubectl get pods -n other",
        "kubectl get nodes -n test-hotel-reservation",
        "kubectl delete pod x -n kube-system",
        "kubectl get pods -n test-hotel-reservation; rm -rf /",
        "kubectl get pods -n test-hotel-reservation && echo x",
        "kubectl get pods -n test-hotel-reservation | cat",
        "kubectl get pods -n test-hotel-reservation > /tmp/x",
        "kubectl get pods -n test-hotel-reservation $(whoami)",
        "kubectl get pods -n test-hotel-reservation `whoami`",
        "kubectl get pods -n $NS",
        "rmdir /",
        "kubectl delete namespaces x",
        "kubectl patch nodes n",
    ],
)
def test_shell_policy_rejects_unscoped_or_metacharacter_commands(policy, command):
    decision = policy.validate_lab_command(
        command, session_namespace="test-hotel-reservation"
    )
    assert decision.allowed is False
    assert decision.code == "COMMAND_REJECTED"


@pytest.mark.parametrize(
    "command",
    [
        "kubectl get node/n1 -n payments",
        "kubectl get pods,nodes -n payments",
        "kubectl get clusterroles.rbac.authorization.k8s.io -n payments",
        "kubectl describe node n -n payments",
    ],
)
def test_shell_policy_rejects_encoded_cluster_scoped_resources(policy, command):
    assert policy.validate_lab_command(command, session_namespace="payments").allowed is False


def test_shell_policy_requires_session_namespace(policy):
    assert policy.validate_lab_command("kubectl get pods -n kube-system").allowed is False
    assert policy.validate_lab_command(
        "kubectl get pods -n kube-system", session_namespace="payments"
    ).allowed is False
    assert policy.validate_lab_command(
        "kubectl get pods -n payments", session_namespace="payments"
    ).allowed is True


def test_policy_denies_action_on_disallowed_resource_kind(policy):
    scale = build_default_action_registry().get("scale_workload")
    decision = policy.evaluate(
        scale,
        TargetRef(
            cluster="primary",
            namespace="payments",
            resource_kind="Service",
            resource_name="api",
        ),
        {"actions:approve"},
    )
    assert decision.allowed is False
    assert decision.code == "TARGET_NOT_ALLOWED"


def test_policy_allows_scale_on_deployment(policy):
    scale = build_default_action_registry().get("scale_workload")
    decision = policy.evaluate(
        scale,
        TargetRef(
            cluster="primary",
            namespace="payments",
            resource_kind="Deployment",
            resource_name="api",
        ),
        {"actions:approve"},
    )
    assert decision.allowed is True


@pytest.mark.parametrize(
    "command",
    [
        "kubectl get cs -n test-hotel-reservation",
        "kubectl get componentstatuses -n test-hotel-reservation",
        "kubectl get myclustercrd -n test-hotel-reservation",
        "kubectl get ingressclass -n test-hotel-reservation",
    ],
)
def test_shell_policy_rejects_unknown_or_cluster_scoped_types(policy, command):
    assert (
        policy.validate_lab_command(
            command, session_namespace="test-hotel-reservation"
        ).allowed
        is False
    )


def test_shell_policy_allows_namespaced_pods(policy):
    assert (
        policy.validate_lab_command(
            "kubectl get pods -n test-hotel-reservation",
            session_namespace="test-hotel-reservation",
        ).allowed
        is True
    )


def test_shell_policy_allows_comma_separated_namespaced_types(policy):
    assert (
        policy.validate_lab_command(
            "kubectl get pods,deployments -n test-hotel-reservation",
            session_namespace="test-hotel-reservation",
        ).allowed
        is True
    )
