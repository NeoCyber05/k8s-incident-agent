from __future__ import annotations

from pathlib import Path

from k8s_incident_agent.agent.skills.models import GraphCapabilities, Skill
from k8s_incident_agent.agent.skills.policy import load_skill_policy, visible_skills


def _skill(name: str) -> Skill:
    return Skill(
        name=name,
        description=f"{name} playbook. Use when testing policy.",
        body="body",
        directory=Path(name),
        content_sha256="abc",
    )


def _write_policy(path: Path) -> Path:
    path.write_text(
        """
version: 1
personas:
  chat:
    allow_write: true
  rca:
    allow_write: false
  benchmark:
    allow_write: true
skills:
  triage-service-degradation:
    personas: [chat, rca]
    effect: read-only
    requires_any: [inspect_active_alerts, query_prometheus_metric]
    optional: [query_loki_logs]
  propose-workload-mitigation:
    personas: [chat]
    effect: may-propose
    requires_all: [scale_workload]
  aiopslab-observe:
    personas: [benchmark]
    effect: read-only
    requires_any: [get_logs, get_metrics, get_traces]
    optional: [get_available_actions]
  orphan-skill:
    personas: [chat]
    effect: read-only
    requires_all: [missing_tool]
""",
        encoding="utf-8",
    )
    return path


def test_requires_any_shows_skill_when_one_capability_exists(tmp_path: Path) -> None:
    policy = load_skill_policy(_write_policy(tmp_path / "policy.yaml"))
    visible = visible_skills(
        (_skill("triage-service-degradation"), _skill("aiopslab-observe")),
        policy,
        "benchmark",
        GraphCapabilities(names=frozenset({"get_logs"}), allow_write=True),
    )

    assert [skill.name for skill in visible] == ["aiopslab-observe"]


def test_requires_all_hides_skill_when_any_required_tool_is_missing(tmp_path: Path) -> None:
    policy = load_skill_policy(_write_policy(tmp_path / "policy.yaml"))
    visible = visible_skills(
        (_skill("propose-workload-mitigation"),),
        policy,
        "chat",
        GraphCapabilities(names=frozenset({"query_prometheus_metric"}), allow_write=True),
    )

    assert visible == ()


def test_may_propose_hidden_when_allow_write_false(tmp_path: Path) -> None:
    policy = load_skill_policy(_write_policy(tmp_path / "policy.yaml"))
    visible = visible_skills(
        (_skill("propose-workload-mitigation"), _skill("triage-service-degradation")),
        policy,
        "chat",
        GraphCapabilities(
            names=frozenset({"scale_workload", "query_prometheus_metric", "inspect_active_alerts"}),
            allow_write=False,
        ),
    )

    assert [skill.name for skill in visible] == ["triage-service-degradation"]


def test_skill_without_matching_persona_is_invisible(tmp_path: Path) -> None:
    policy = load_skill_policy(_write_policy(tmp_path / "policy.yaml"))
    visible = visible_skills(
        (_skill("propose-workload-mitigation"),),
        policy,
        "rca",
        GraphCapabilities(names=frozenset({"scale_workload"}), allow_write=True),
    )

    assert visible == ()


def test_skill_without_policy_entry_is_invisible(tmp_path: Path) -> None:
    policy = load_skill_policy(_write_policy(tmp_path / "policy.yaml"))
    visible = visible_skills(
        (_skill("unknown-playbook"),),
        policy,
        "chat",
        GraphCapabilities(names=frozenset({"query_prometheus_metric"}), allow_write=True),
    )

    assert visible == ()
