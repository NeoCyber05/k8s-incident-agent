from __future__ import annotations

from pathlib import Path

from k8s_incident_agent.agent.skills.parser import parse_skill_md


def _write_skill(root: Path, name: str, frontmatter: str, body: str = "Follow the checklist.\n") -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    path = directory / "SKILL.md"
    path.write_text(f"---\n{frontmatter}---\n{body}", encoding="utf-8")
    return path


def test_parses_valid_kebab_case_skill(tmp_path: Path) -> None:
    path = _write_skill(
        tmp_path,
        "triage-service-degradation",
        (
            "name: triage-service-degradation\n"
            "description: Correlate alerts with metrics and logs. Use when a service is slow, erroring, or drifting from baseline.\n"
        ),
    )

    skill, errors = parse_skill_md(path)

    assert errors == ()
    assert skill is not None
    assert skill.name == "triage-service-degradation"
    assert "Use when" in skill.description
    assert skill.body.startswith("Follow the checklist.")
    assert skill.directory == path.parent


def test_rejects_snake_case_name(tmp_path: Path) -> None:
    path = _write_skill(
        tmp_path,
        "investigate_metrics",
        (
            "name: investigate_metrics\n"
            "description: Query Prometheus. Use when CPU or memory looks wrong.\n"
        ),
    )

    skill, errors = parse_skill_md(path)

    assert skill is None
    assert any(error.code == "invalid_name" for error in errors)


def test_rejects_directory_mismatch(tmp_path: Path) -> None:
    path = _write_skill(
        tmp_path,
        "other-dir",
        (
            "name: triage-service-degradation\n"
            "description: Correlate alerts with metrics and logs. Use when a service is slow.\n"
        ),
    )

    skill, errors = parse_skill_md(path)

    assert skill is None
    assert any(error.code == "directory_mismatch" for error in errors)


def test_rejects_description_without_use_when(tmp_path: Path) -> None:
    path = _write_skill(
        tmp_path,
        "triage-service-degradation",
        "name: triage-service-degradation\ndescription: Correlate alerts with metrics and logs.\n",
    )

    skill, errors = parse_skill_md(path)

    assert skill is None
    assert any(error.code == "description_missing_when" for error in errors)


def test_rejects_unknown_frontmatter_keys(tmp_path: Path) -> None:
    path = _write_skill(
        tmp_path,
        "triage-service-degradation",
        (
            "name: triage-service-degradation\n"
            "description: Correlate alerts with metrics. Use when latency spikes.\n"
            "when_to_use: never put this in frontmatter\n"
        ),
    )

    skill, errors = parse_skill_md(path)

    assert skill is None
    assert any(error.code == "unknown_frontmatter" for error in errors)


def test_rejects_nested_metadata(tmp_path: Path) -> None:
    path = _write_skill(
        tmp_path,
        "triage-service-degradation",
        (
            "name: triage-service-degradation\n"
            "description: Correlate alerts with metrics. Use when latency spikes.\n"
            "metadata:\n  author: vietops\n  nested:\n    x: '1'\n"
        ),
    )

    skill, errors = parse_skill_md(path)

    assert skill is None
    assert any(error.code == "invalid_metadata" for error in errors)


def test_rejects_oversize_body(tmp_path: Path) -> None:
    path = _write_skill(
        tmp_path,
        "triage-service-degradation",
        (
            "name: triage-service-degradation\n"
            "description: Correlate alerts with metrics. Use when latency spikes.\n"
        ),
        body=("x\n" * 501),
    )

    skill, errors = parse_skill_md(path)

    assert skill is None
    assert any(error.code == "body_too_large" for error in errors)
