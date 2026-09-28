from __future__ import annotations

from pathlib import Path

from aiops_its.agent.skills.models import GraphCapabilities
from aiops_its.agent.skills.policy import load_skill_policy, visible_skills
from aiops_its.agent.skills.registry import SkillRegistry

REPO_ROOT = Path(__file__).resolve().parents[4]
SKILLS_ROOT = REPO_ROOT / "skills"
POLICY_PATH = REPO_ROOT / "config" / "agent-skill-policy.yaml"

CHAT_CAPABILITIES = GraphCapabilities(
    names=frozenset(
        {
            "inspect_active_alerts",
            "query_prometheus_metric",
            "query_loki_logs",
            "query_traces",
            "inspect_kubernetes_workloads",
            "inspect_kubernetes_events",
            "inspect_kubernetes_service",
            "search_runbooks",
            "scale_workload",
        }
    ),
    allow_write=True,
)


def test_production_tree_parses_without_errors() -> None:
    registry = SkillRegistry.load(SKILLS_ROOT)
    assert registry.errors() == ()
    assert {skill.name for skill in registry.all()} == {
        "aiopslab-mitigate",
        "aiopslab-observe",
        "consult-runbook",
        "investigate-kubernetes-workload",
        "propose-its-field-action",
        "propose-workload-mitigation",
        "triage-its-field-incident",
        "triage-service-degradation",
    }


def test_chat_persona_sees_operational_skills() -> None:
    registry = SkillRegistry.load(SKILLS_ROOT)
    policy = load_skill_policy(POLICY_PATH)
    visible = visible_skills(registry.all(), policy, "chat", CHAT_CAPABILITIES)
    assert [skill.name for skill in visible] == [
        "consult-runbook",
        "investigate-kubernetes-workload",
        "propose-workload-mitigation",
        "triage-service-degradation",
    ]


def test_mitigation_hidden_when_writes_are_disabled() -> None:
    registry = SkillRegistry.load(SKILLS_ROOT)
    policy = load_skill_policy(POLICY_PATH)
    visible = visible_skills(
        registry.all(),
        policy,
        "chat",
        GraphCapabilities(names=CHAT_CAPABILITIES.names, allow_write=False),
    )
    assert "propose-workload-mitigation" not in {skill.name for skill in visible}
    assert "triage-service-degradation" in {skill.name for skill in visible}


ITS_READ_CAPABILITIES = frozenset(
    {
        "inspect_its_topology",
        "inspect_its_field_state",
        "locate_its_upstream_failure",
        "compute_its_blast_radius",
        "query_its_metric_history",
        "query_its_device_events",
        "search_runbooks",
    }
)


def test_its_skills_follow_its_tool_availability() -> None:
    registry = SkillRegistry.load(SKILLS_ROOT)
    policy = load_skill_policy(POLICY_PATH)

    def names(capabilities: frozenset[str], persona: str = "chat", allow_write: bool = True) -> set[str]:
        caps = GraphCapabilities(names=capabilities, allow_write=allow_write)
        return {skill.name for skill in visible_skills(registry.all(), policy, persona, caps)}

    assert "triage-its-field-incident" not in names(CHAT_CAPABILITIES.names)
    assert "triage-its-field-incident" in names(ITS_READ_CAPABILITIES)
    assert "triage-its-field-incident" in names(ITS_READ_CAPABILITIES, persona="rca", allow_write=False)
    # Proposals need an ITS action tool and a write-capable persona.
    assert "propose-its-field-action" not in names(ITS_READ_CAPABILITIES)
    with_actions = ITS_READ_CAPABILITIES | {"its_create_field_work_order"}
    assert "propose-its-field-action" in names(with_actions)
    assert "propose-its-field-action" not in names(with_actions, allow_write=False)
