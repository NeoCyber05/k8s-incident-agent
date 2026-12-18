from __future__ import annotations

from pathlib import Path

import pytest

from k8s_incident_agent.agent.skills.models import Skill
from k8s_incident_agent.agent.tools.load_skill import LoadSkillTool


def _skill(name: str) -> Skill:
    return Skill(
        name=name,
        description=f"{name}. Use when testing.",
        body="PLAYBOOK BODY MUST NOT LEAK",
        directory=Path(name),
        content_sha256="deadbeef",
    )


@pytest.mark.asyncio
async def test_success_omits_body_from_tool_data() -> None:
    tool = LoadSkillTool(skills=(_skill("consult-runbook"),))
    result = await tool.safe_execute(name="consult-runbook")
    assert result.status == "success"
    assert result.data == {"name": "consult-runbook", "content_sha256": "deadbeef"}
    assert "PLAYBOOK" not in str(result.data)
    assert result.summary == "Loaded skill consult-runbook"


@pytest.mark.asyncio
async def test_hidden_name_returns_catalog() -> None:
    tool = LoadSkillTool(skills=(_skill("consult-runbook"),))
    result = await tool.safe_execute(name="propose-workload-mitigation")
    assert result.status == "error"
    assert result.error == "SkillNotVisible"
    assert result.data == {"catalog": ["consult-runbook"]}
    assert "PLAYBOOK" not in (result.summary or "")


@pytest.mark.asyncio
async def test_repeat_load_returns_skill_already_loaded() -> None:
    tool = LoadSkillTool(
        skills=(_skill("consult-runbook"),),
        already_loaded={"consult-runbook"},
    )
    result = await tool.safe_execute(name="consult-runbook")
    assert result.status == "error"
    assert result.error == "SkillAlreadyLoaded"
    assert result.data == {"name": "consult-runbook"}
    assert result.summary == "Skill 'consult-runbook' is already loaded."
