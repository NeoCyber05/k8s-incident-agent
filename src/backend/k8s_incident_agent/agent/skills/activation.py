"""Chat-only skill activation snapshot passed into the conversational graph."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from k8s_incident_agent.agent.skills.catalog import render_skill_catalog
from k8s_incident_agent.agent.skills.models import GraphCapabilities, Skill, SkillPolicy
from k8s_incident_agent.agent.skills.policy import load_skill_policy, visible_skills
from k8s_incident_agent.agent.skills.registry import SkillRegistry
from k8s_incident_agent.platform_kernel.config import settings


@dataclass(frozen=True)
class ChatSkillRuntime:
    catalog_text: str
    skills: Mapping[str, Skill]
    domain_tools_by_skill: Mapping[str, frozenset[str]]
    revision: str
    max_skill_attempts: int = 6
    max_unique_loads: int = 3


def capabilities_from_registry(tool_registry: Any) -> GraphCapabilities:
    names: set[str] = set()
    allow_write = False
    list_tools = getattr(tool_registry, "list_tools", None)
    if callable(list_tools):
        tools = list_tools()
    else:
        tools = []
        for schema in tool_registry.to_llm_tools():
            name = str(schema.get("function", {}).get("name", ""))
            if name:
                tool = tool_registry.get(name)
                tools.append(tool if tool is not None else type("Tool", (), {"name": name, "mode": "read"})())
    for tool in tools:
        name = str(getattr(tool, "name", "") or "")
        if name:
            names.add(name)
        if getattr(tool, "mode", "read") == "write":
            allow_write = True
    return GraphCapabilities(names=frozenset(names), allow_write=allow_write)


def resolve_skills_root() -> Path:
    if settings.AGENT_SKILLS_ROOT:
        return Path(settings.AGENT_SKILLS_ROOT)
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "config" / "agent-skill-policy.yaml").is_file() and (parent / "skills").is_dir():
            return parent / "skills"
    return Path("skills")


def resolve_policy_path() -> Path:
    if settings.AGENT_SKILL_POLICY_PATH:
        return Path(settings.AGENT_SKILL_POLICY_PATH)
    current = Path(__file__).resolve()
    for parent in current.parents:
        candidate = parent / "config" / "agent-skill-policy.yaml"
        if candidate.is_file():
            return candidate
    return Path("config/agent-skill-policy.yaml")


def build_chat_skill_runtime(
    tool_registry: Any,
    *,
    persona: str = "chat",
    registry: SkillRegistry | None = None,
    policy: SkillPolicy | None = None,
) -> ChatSkillRuntime | None:
    if not settings.AGENT_SKILL_ACTIVATION:
        return None
    snapshot = registry or SkillRegistry.load(resolve_skills_root())
    loaded_policy = policy or load_skill_policy(resolve_policy_path())
    visible = visible_skills(
        snapshot.all(),
        loaded_policy,
        persona,
        capabilities_from_registry(tool_registry),
    )
    domain_tools = {
        entry.name: frozenset(entry.requires_all + entry.requires_any + entry.optional)
        for entry in loaded_policy.skills.values()
    }
    return ChatSkillRuntime(
        catalog_text=render_skill_catalog(visible),
        skills={skill.name: skill for skill in visible},
        domain_tools_by_skill=domain_tools,
        revision=snapshot.revision(),
    )
