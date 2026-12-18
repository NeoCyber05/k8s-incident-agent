"""Immutable on-disk Agent Skills snapshot."""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from k8s_incident_agent.agent.skills.models import Skill, SkillError
from k8s_incident_agent.agent.skills.parser import parse_skill_md


class SkillRegistry:
    def __init__(
        self,
        skills: tuple[Skill, ...] = (),
        errors: tuple[SkillError, ...] = (),
        revision: str = "",
    ) -> None:
        self._skills = {skill.name: skill for skill in skills}
        self._errors = errors
        self._revision = revision or _revision_for(skills)

    @classmethod
    def load(cls, skills_root: Path) -> "SkillRegistry":
        root = Path(skills_root)
        if not root.is_dir():
            return cls(
                errors=(SkillError(root, "missing_skills_root", "skills directory was not found"),),
                revision="empty",
            )

        parsed: list[tuple[Path, Skill]] = []
        errors: list[SkillError] = []
        for path in sorted(root.rglob("SKILL.md")):
            skill, parse_errors = parse_skill_md(path)
            errors.extend(parse_errors)
            if skill is not None:
                parsed.append((path, skill))

        by_name: dict[str, list[tuple[Path, Skill]]] = defaultdict(list)
        for path, skill in parsed:
            by_name[skill.name].append((path, skill))

        unique: list[Skill] = []
        for name, copies in by_name.items():
            if len(copies) == 1:
                unique.append(copies[0][1])
                continue
            for path, _skill in copies:
                errors.append(
                    SkillError(path, "duplicate_name", f"duplicate skill name {name!r} is excluded")
                )

        unique_skills = tuple(sorted(unique, key=lambda item: item.name))
        return cls(skills=unique_skills, errors=tuple(errors), revision=_revision_for(unique_skills))

    def all(self) -> tuple[Skill, ...]:
        return tuple(self._skills[name] for name in sorted(self._skills))

    def get(self, name: str) -> Skill | None:
        return self._skills.get(name)

    def errors(self) -> tuple[SkillError, ...]:
        return self._errors

    def revision(self) -> str:
        return self._revision


def _revision_for(skills: tuple[Skill, ...]) -> str:
    material = "\n".join(f"{skill.name}:{skill.content_sha256}" for skill in sorted(skills, key=lambda item: item.name))
    return sha256(material.encode("utf-8")).hexdigest()
