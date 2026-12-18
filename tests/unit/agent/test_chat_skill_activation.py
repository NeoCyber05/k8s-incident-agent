from __future__ import annotations

from pathlib import Path

import pytest

from k8s_incident_agent.agent.chat.graph import run_chat_graph
from k8s_incident_agent.agent.chat.provider import FakeChatModelProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision, ChatToolCall
from k8s_incident_agent.agent.skills.activation import ChatSkillRuntime
from k8s_incident_agent.agent.skills.models import Skill
from k8s_incident_agent.agent.tools import ToolResult
from k8s_incident_agent.agent.tools.load_skill import LoadSkillTool


class RecordingSink:
    def __init__(self) -> None:
        self.events = []

    def emit(self, event_type, payload):
        self.events.append(type("Event", (), {"type": event_type, "payload": payload})())


class ModeTool:
    def __init__(self, name: str, mode: str = "read") -> None:
        self.name = name
        self.mode = mode


class RecordingRegistry:
    def __init__(self, tools: dict[str, object]) -> None:
        self._tools = tools
        self.executed: list[tuple[str, dict]] = []

    def get(self, name):
        return self._tools.get(name)

    def list_tools(self):
        return list(self._tools.values())

    def to_llm_tools(self):
        return [{"type": "function", "function": {"name": name}} for name in self._tools]

    async def execute(self, tool_name, **kwargs):
        self.executed.append((tool_name, kwargs))
        tool = self._tools[tool_name]
        if hasattr(tool, "safe_execute"):
            return await tool.safe_execute(**kwargs)
        return ToolResult(status="success", summary=f"{tool_name} completed", data={"value": 1})


class CapturingProvider(FakeChatModelProvider):
    def __init__(self, decisions, answer: str = "Không có dữ liệu bất thường.") -> None:
        super().__init__(decisions, answer=answer)
        self.require_tool_flags: list[bool] = []
        self.decide_messages: list[list[dict]] = []
        self.decide_tools: list[list] = []

    async def decide(self, messages, tools, *, require_tool: bool = False, system_prompt=None, **kwargs):
        self.require_tool_flags.append(require_tool)
        self.decide_messages.append(list(messages))
        self.decide_tools.append(list(tools))
        return await super().decide(messages, tools, require_tool=require_tool)


def _skill() -> Skill:
    return Skill(
        name="consult-runbook",
        description="Search runbooks. Use when a symptom is known.",
        body="PLAYBOOK BODY ONCE",
        directory=Path("consult-runbook"),
        content_sha256="hash-1",
    )


def _runtime(skill: Skill | None = None) -> ChatSkillRuntime:
    skill = skill or _skill()
    return ChatSkillRuntime(
        catalog_text=f"<available_skills>\n{skill.name}: {skill.description}\n</available_skills>",
        skills={skill.name: skill},
        domain_tools_by_skill={skill.name: frozenset({"search_runbooks", "query_prometheus_metric"})},
        revision="rev-1",
        max_skill_attempts=6,
        max_unique_loads=3,
    )


def _registry(skill: Skill | None = None, *, with_write: bool = False) -> RecordingRegistry:
    skill = skill or _skill()
    tools: dict[str, object] = {
        "load_skill": LoadSkillTool(skills=(skill,)),
        "query_prometheus_metric": ModeTool("query_prometheus_metric"),
        "search_runbooks": ModeTool("search_runbooks"),
    }
    if with_write:
        tools["scale_workload"] = ModeTool("scale_workload", mode="write")
    return RecordingRegistry(tools)


@pytest.mark.asyncio
async def test_load_skill_does_not_satisfy_requires_evidence() -> None:
    skill = _skill()
    registry = _registry(skill)
    provider = CapturingProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Nạp playbook.",
                tool_calls=[ChatToolCall(id="s1", name="load_skill", arguments={"name": skill.name})],
            ),
            ChatDecision(
                kind="call_tool",
                message="Đọc metric.",
                tool_calls=[
                    ChatToolCall(id="m1", name="query_prometheus_metric", arguments={"service": "checkout"})
                ],
            ),
            ChatDecision(kind="respond", message=""),
        ]
    )

    await run_chat_graph(
        "Kiểm tra CPU checkout",
        [],
        provider,
        registry,
        RecordingSink(),
        run_id="00000000-0000-0000-0000-000000000101",
        skill_runtime=_runtime(skill),
    )

    assert provider.require_tool_flags[0] is True
    assert provider.require_tool_flags[1] is True
    assert registry.executed[0][0] == "load_skill"
    assert registry.executed[1][0] == "query_prometheus_metric"


@pytest.mark.asyncio
async def test_mixed_activation_and_write_executes_only_activation() -> None:
    skill = _skill()
    registry = _registry(skill, with_write=True)
    provider = CapturingProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Nạp và scale.",
                tool_calls=[
                    ChatToolCall(id="s1", name="load_skill", arguments={"name": skill.name}),
                    ChatToolCall(
                        id="w1",
                        name="scale_workload",
                        arguments={"cluster": "c", "namespace": "ns", "workload": "api", "replicas": 3, "reason": "cpu"},
                    ),
                ],
            ),
            ChatDecision(kind="respond", message="Đã nạp playbook."),
        ]
    )
    sink = RecordingSink()

    await run_chat_graph(
        "Scale checkout vì CPU cao",
        [],
        provider,
        registry,
        sink,
        run_id="00000000-0000-0000-0000-000000000102",
        skill_runtime=_runtime(skill),
    )

    assert [name for name, _args in registry.executed] == ["load_skill"]
    assert not any(event.type == "action_proposed" for event in sink.events)


@pytest.mark.asyncio
async def test_loaded_body_appears_once_in_later_prompts_and_not_in_events() -> None:
    skill = _skill()
    registry = _registry(skill)
    provider = CapturingProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Nạp playbook.",
                tool_calls=[ChatToolCall(id="s1", name="load_skill", arguments={"name": skill.name})],
            ),
            ChatDecision(
                kind="call_tool",
                message="Đọc metric.",
                tool_calls=[
                    ChatToolCall(id="m1", name="query_prometheus_metric", arguments={"service": "checkout"})
                ],
            ),
            ChatDecision(kind="respond", message=""),
        ]
    )
    sink = RecordingSink()

    await run_chat_graph(
        "Kiểm tra CPU checkout",
        [],
        provider,
        registry,
        sink,
        run_id="00000000-0000-0000-0000-000000000103",
        skill_runtime=_runtime(skill),
    )

    second = "\n".join(str(message.get("content", "")) for message in provider.decide_messages[1])
    assert second.count("PLAYBOOK BODY ONCE") == 1
    assert "consult-runbook" in provider.decide_messages[0][0]["content"]
    assert "PLAYBOOK BODY ONCE" not in provider.decide_messages[0][0]["content"]
    completed = [event for event in sink.events if event.type == "tool_completed"]
    assert completed
    assert all("PLAYBOOK BODY ONCE" not in str(event.payload) for event in sink.events)


@pytest.mark.asyncio
async def test_hidden_skill_attempts_cannot_loop_forever() -> None:
    skill = _skill()
    runtime = ChatSkillRuntime(
        catalog_text="<available_skills>\nconsult-runbook: x. Use when y.\n</available_skills>",
        skills={skill.name: skill},
        domain_tools_by_skill={skill.name: frozenset({"query_prometheus_metric"})},
        revision="rev-1",
        max_skill_attempts=3,
        max_unique_loads=3,
    )
    registry = _registry(skill)
    hidden = ChatToolCall(id="hidden", name="load_skill", arguments={"name": "missing-skill"})
    provider = CapturingProvider(
        [
            ChatDecision(kind="call_tool", message="Nạp.", tool_calls=[hidden]),
            ChatDecision(kind="call_tool", message="Nạp.", tool_calls=[hidden]),
            ChatDecision(kind="call_tool", message="Nạp.", tool_calls=[hidden]),
            ChatDecision(kind="call_tool", message="Nạp.", tool_calls=[hidden]),
            ChatDecision(kind="call_tool", message="Nạp.", tool_calls=[hidden]),
            ChatDecision(kind="respond", message="Không nạp được playbook."),
        ]
    )

    await run_chat_graph(
        "Kiểm tra CPU",
        [],
        provider,
        registry,
        RecordingSink(),
        run_id="00000000-0000-0000-0000-000000000104",
        max_iterations=2,
        skill_runtime=runtime,
    )

    load_calls = [item for item in registry.executed if item[0] == "load_skill"]
    assert 1 <= len(load_calls) <= 3
    assert len(provider.require_tool_flags) <= 2 + 3


@pytest.mark.asyncio
async def test_write_still_emits_action_proposed_when_skills_enabled() -> None:
    skill = _skill()
    registry = _registry(skill, with_write=True)
    provider = CapturingProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Đề xuất scale.",
                tool_calls=[
                    ChatToolCall(
                        id="w1",
                        name="scale_workload",
                        arguments={"cluster": "c", "namespace": "ns", "workload": "api", "replicas": 3, "reason": "cpu"},
                    )
                ],
            )
        ]
    )
    sink = RecordingSink()
    await run_chat_graph(
        "Scale checkout",
        [],
        provider,
        registry,
        sink,
        run_id="00000000-0000-0000-0000-000000000105",
        skill_runtime=_runtime(skill),
    )
    assert any(event.type == "action_proposed" for event in sink.events)
    assert registry.executed == [
        ("scale_workload", {"cluster": "c", "namespace": "ns", "workload": "api", "replicas": 3, "reason": "cpu"})
    ]


@pytest.mark.asyncio
async def test_empty_catalog_does_not_advertise_load_skill() -> None:
    runtime = ChatSkillRuntime(
        catalog_text="",
        skills={},
        domain_tools_by_skill={},
        revision="empty",
    )
    registry = RecordingRegistry({"query_prometheus_metric": ModeTool("query_prometheus_metric")})
    provider = CapturingProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Đọc metric.",
                tool_calls=[ChatToolCall(id="m1", name="query_prometheus_metric", arguments={})],
            ),
            ChatDecision(kind="respond", message=""),
        ]
    )
    await run_chat_graph(
        "Kiểm tra CPU",
        [],
        provider,
        registry,
        RecordingSink(),
        run_id="00000000-0000-0000-0000-000000000106",
        skill_runtime=runtime,
    )
    advertised = {item["function"]["name"] for item in provider.decide_tools[0]}
    assert "load_skill" not in advertised


@pytest.mark.asyncio
async def test_repeat_skill_activation_records_already_loaded_and_does_not_duplicate() -> None:
    skill = _skill()
    registry = _registry(skill)
    provider = CapturingProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Nạp lần 1.",
                tool_calls=[ChatToolCall(id="s1", name="load_skill", arguments={"name": skill.name})],
            ),
            ChatDecision(
                kind="call_tool",
                message="Nạp lại cùng skill.",
                tool_calls=[ChatToolCall(id="s2", name="load_skill", arguments={"name": skill.name})],
            ),
            ChatDecision(kind="respond", message="Đã nạp."),
        ]
    )
    sink = RecordingSink()
    state = await run_chat_graph(
        "Kiểm tra hệ thống",
        [],
        provider,
        registry,
        sink,
        run_id="00000000-0000-0000-0000-000000000107",
        skill_runtime=_runtime(skill),
    )
    assert state.get("unique_skill_loads") == 1
    assert state.get("skill_attempts") == 2
    completed = [event for event in sink.events if event.type == "tool_completed"]
    assert any(getattr(event, "payload", {}).get("error") == "SkillAlreadyLoaded" for event in completed)

