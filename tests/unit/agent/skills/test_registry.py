from __future__ import annotations

from pathlib import Path

from k8s_incident_agent.agent.skills.catalog import render_skill_catalog
from k8s_incident_agent.agent.skills.models import Skill
from k8s_incident_agent.agent.skills.registry import SkillRegistry


def _write_skill(root: Path, name: str, description: str, body: str = "Checklist.\n") -> None:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        (
            "---\n"
            f"name: {name}\n"
            f"description: {description}\n"
            "---\n"
            f"{body}"
        ),
        encoding="utf-8",
    )


def test_loads_valid_skills_and_skips_corrupt_files(tmp_path: Path) -> None:
    _write_skill(
        tmp_path,
        "triage-service-degradation",
        "Correlate alerts with metrics. Use when a service is slow.",
    )
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "SKILL.md").write_text("not a skill", encoding="utf-8")

    registry = SkillRegistry.load(tmp_path)

    assert [skill.name for skill in registry.all()] == ["triage-service-degradation"]
    assert any(error.code == "missing_frontmatter" for error in registry.errors())
    assert registry.get("triage-service-degradation") is not None
    assert registry.revision()


def test_duplicate_name_excludes_every_copy(tmp_path: Path) -> None:
    _write_skill(tmp_path, "triage-service-degradation", "First copy. Use when latency spikes.")
    nested = tmp_path / "nested"
    _write_skill(nested, "triage-service-degradation", "Second copy. Use when latency spikes.")

    registry = SkillRegistry.load(tmp_path)

    assert registry.get("triage-service-degradation") is None
    assert registry.all() == ()
    assert sum(1 for error in registry.errors() if error.code == "duplicate_name") >= 2


def test_missing_root_is_empty_catalog(tmp_path: Path) -> None:
    registry = SkillRegistry.load(tmp_path / "missing")

    assert registry.all() == ()
    assert any(error.code == "missing_skills_root" for error in registry.errors())


def test_revision_is_stable_for_the_same_files(tmp_path: Path) -> None:
    _write_skill(tmp_path, "consult-runbook", "Search operator runbooks. Use when a symptom is already known.")
    first = SkillRegistry.load(tmp_path)
    second = SkillRegistry.load(tmp_path)
    assert first.revision() == second.revision()


def test_catalog_renders_name_and_description_only() -> None:
    skill = Skill(
        name="consult-runbook",
        description="Search operator runbooks. Use when a symptom is already known.",
        body="SECRET PLAYBOOK BODY",
        directory=Path("consult-runbook"),
        content_sha256="abc",
    )

    rendered = render_skill_catalog((skill,))

    assert "consult-runbook:" in rendered
    assert "Search operator runbooks" in rendered
    assert "SECRET PLAYBOOK BODY" not in rendered
    assert "<available_skills>" in rendered
