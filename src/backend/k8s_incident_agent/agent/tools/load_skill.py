"""On-demand Agent Skills loader. Never returns playbook bodies in tool data."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from pydantic import BaseModel, Field

from k8s_incident_agent.agent.skills.models import Skill
from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult


class LoadSkillArgs(BaseModel):
    name: str = Field(min_length=1, max_length=64, description="Visible skill name to load.")


class LoadSkillTool(AgentTool):
    name = "load_skill"
    description = (
        "Load the full playbook for a skill listed in <available_skills>. "
        "This is not operational evidence. After loading, call a domain tool before answering."
    )
    args_schema = LoadSkillArgs
    mode = "read"

    def __init__(
        self,
        skills: Iterable[Skill],
        already_loaded: Iterable[str] | Callable[[], Iterable[str]] | None = None,
    ) -> None:
        self._skills = {skill.name: skill for skill in skills}
        self._already_loaded = already_loaded

    async def execute(self, **kwargs: object) -> ToolResult:
        name = str(kwargs["name"]).strip()
        already_loaded_names: set[str] = set()
        if callable(self._already_loaded):
            already_loaded_names = set(self._already_loaded())
        elif self._already_loaded is not None:
            already_loaded_names = set(self._already_loaded)

        if name in already_loaded_names:
            return ToolResult(
                status="error",
                summary=f"Skill {name!r} is already loaded.",
                error="SkillAlreadyLoaded",
                data={"name": name},
            )

        skill = self._skills.get(name)
        if skill is None:
            catalog = sorted(self._skills)
            return ToolResult(
                status="error",
                summary=f"Skill {name!r} is not in this agent's catalog.",
                error="SkillNotVisible",
                data={"catalog": catalog},
            )
        return ToolResult(
            status="success",
            summary=f"Loaded skill {skill.name}",
            data={"name": skill.name, "content_sha256": skill.content_sha256},
        )
