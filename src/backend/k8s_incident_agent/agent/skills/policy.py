"""Load K8s Incident Agent skill policy and compute the visible catalog."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import yaml

from k8s_incident_agent.agent.skills.models import (
    GraphCapabilities,
    PersonaPolicy,
    Skill,
    SkillError,
    SkillPolicy,
    SkillPolicyEntry,
)

_EFFECTS = frozenset({"read-only", "may-propose"})


def load_skill_policy(path: Path) -> SkillPolicy:
    errors: list[SkillError] = []
    if not path.is_file():
        return SkillPolicy(
            personas={},
            skills={},
            errors=(SkillError(path, "missing_policy", "skill policy file was not found"),),
        )
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return SkillPolicy(
            personas={},
            skills={},
            errors=(SkillError(path, "invalid_policy_yaml", str(exc)),),
        )
    if not isinstance(raw, dict):
        return SkillPolicy(
            personas={},
            skills={},
            errors=(SkillError(path, "invalid_policy_yaml", "policy root must be a mapping"),),
        )

    personas: dict[str, PersonaPolicy] = {}
    for name, body in dict(raw.get("personas") or {}).items():
        if not isinstance(body, dict):
            errors.append(SkillError(path, "invalid_persona", f"persona {name!r} must be a mapping"))
            continue
        personas[str(name)] = PersonaPolicy(name=str(name), allow_write=bool(body.get("allow_write")))

    skills: dict[str, SkillPolicyEntry] = {}
    for name, body in dict(raw.get("skills") or {}).items():
        entry = _parse_entry(path, str(name), body, errors)
        if entry is not None:
            skills[entry.name] = entry

    return SkillPolicy(personas=personas, skills=skills, errors=tuple(errors))


def visible_skills(
    skills: Iterable[Skill],
    policy: SkillPolicy,
    persona: str,
    capabilities: GraphCapabilities,
) -> tuple[Skill, ...]:
    persona_policy = policy.personas.get(persona)
    if persona_policy is None:
        return ()
    visible: list[Skill] = []
    for skill in skills:
        entry = policy.skills.get(skill.name)
        if entry is None or persona not in entry.personas:
            continue
        if entry.effect == "may-propose" and not (persona_policy.allow_write and capabilities.allow_write):
            continue
        if entry.requires_all and not set(entry.requires_all) <= capabilities.names:
            continue
        if entry.requires_any and not set(entry.requires_any) & capabilities.names:
            continue
        visible.append(skill)
    return tuple(visible)


def _parse_entry(
    path: Path,
    name: str,
    body: object,
    errors: list[SkillError],
) -> SkillPolicyEntry | None:
    if not isinstance(body, dict):
        errors.append(SkillError(path, "invalid_skill_policy", f"{name} must be a mapping"))
        return None
    effect = str(body.get("effect") or "")
    if effect not in _EFFECTS:
        errors.append(SkillError(path, "invalid_skill_policy", f"{name} has unsupported effect {effect!r}"))
        return None
    personas = tuple(str(item) for item in (body.get("personas") or ()))
    if not personas:
        errors.append(SkillError(path, "invalid_skill_policy", f"{name} must list at least one persona"))
        return None
    return SkillPolicyEntry(
        name=name,
        personas=personas,
        effect=effect,  # type: ignore[arg-type]
        requires_all=tuple(str(item) for item in (body.get("requires_all") or ())),
        requires_any=tuple(str(item) for item in (body.get("requires_any") or ())),
        optional=tuple(str(item) for item in (body.get("optional") or ())),
    )
