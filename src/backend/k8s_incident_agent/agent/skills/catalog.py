"""Render the always-on skill catalog for a model prompt."""

from __future__ import annotations

from collections.abc import Sequence

from k8s_incident_agent.agent.skills.models import Skill

_CATALOG_FOOTER = (
    "Call load_skill with the skill name before following a playbook. "
    "Do not invent playbook steps. Loading a skill is not evidence; still query "
    "telemetry before answering operational claims."
)


def render_skill_catalog(skills: Sequence[Skill]) -> str:
    if not skills:
        return ""
    lines = ["<available_skills>"]
    for skill in skills:
        lines.append(f"{skill.name}: {skill.description}")
    lines.append("</available_skills>")
    lines.append(_CATALOG_FOOTER)
    return "\n".join(lines)
