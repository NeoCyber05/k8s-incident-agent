from __future__ import annotations

from pathlib import Path

from k8s_incident_agent.agent.skills.models import GraphCapabilities
from k8s_incident_agent.agent.skills.policy import load_skill_policy, visible_skills
from k8s_incident_agent.agent.skills.registry import SkillRegistry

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
        "propose-workload-mitigation",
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
