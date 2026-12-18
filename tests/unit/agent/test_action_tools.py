from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from k8s_incident_agent.agent.chat.graph import run_chat_graph
from k8s_incident_agent.agent.chat.provider import FakeChatModelProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision, ChatEventEnvelope, ChatToolCall
from k8s_incident_agent.agent.tools import ToolResult
from k8s_incident_agent.agent.tools.actions import ProposeScaleWorkloadTool
from k8s_incident_agent.agent.tools.base import AgentTool


VALID_ARGS = {
    "cluster": "primary",
    "namespace": "payments",
    "workload": "api",
    "replicas": 3,
    "reason": "restore capacity",
}


class RecordingSink:
    def __init__(self):
        self.events = []

    def emit(self, event_type, payload):
        self.events.append(type("Event", (), {"type": event_type, "payload": payload})())


class RecordingRegistry:
    def __init__(self, result):
        self.registered_names = {"scale_workload"}
        self.executed = []
        self.result = result

    def get(self, name):
        if name not in self.registered_names:
            return None
        return SimpleNamespace(name=name, mode="write")

    def to_llm_tools(self):
        return [{"type": "function", "function": {"name": "scale_workload"}}]

    async def execute(self, name, **kwargs):
        self.executed.append((name, kwargs))
        return self.result


@pytest.mark.asyncio
async def test_scale_tool_only_creates_request():
    runner = AsyncMock()
    action_service = AsyncMock()
    action_service.propose = AsyncMock(
        return_value=SimpleNamespace(
            id="a-1",
            state=SimpleNamespace(value="awaiting_approval"),
            fingerprint="f" * 64,
            action_name="scale_workload",
        )
    )
    tool = ProposeScaleWorkloadTool(action_service)
    result = await tool.safe_execute(
        cluster="primary",
        namespace="payments",
        workload="api",
        replicas=3,
        reason="restore capacity",
    )
    assert result.status == "awaiting_approval"
    assert result.data["action_id"]
    action_service.propose.assert_awaited_once()
    runner.execute.assert_not_called()


@pytest.mark.asyncio
async def test_action_proposal_follows_narration_and_does_not_emit_tool_completed():
    sink = RecordingSink()
    registry = RecordingRegistry(
        result=ToolResult(
            status="awaiting_approval",
            summary="Approval required",
            data={"action_id": "a-1", "state": "awaiting_approval"},
        )
    )
    provider = FakeChatModelProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Đề xuất điều chỉnh số replica.",
                tool_calls=[
                    ChatToolCall(id="c-1", name="scale_workload", arguments=VALID_ARGS)
                ],
            )
        ],
        answer="Hành động đang chờ phê duyệt.",
    )
    await run_chat_graph(
        "Khôi phục checkout",
        [],
        provider,
        registry,
        sink,
        run_id="00000000-0000-0000-0000-000000000001",
    )
    assert [event.type for event in sink.events] == [
        "agent_message",
        "action_proposed",
        "answer_started",
        "answer_delta",
    ]
    assert sink.events[1].payload["state"] == "awaiting_approval"


@pytest.mark.parametrize(
    "event_type",
    ["approval_resolved", "action_started", "action_completed", "verification_completed"],
)
def test_action_lifecycle_events_are_accepted_for_the_same_action_id(event_type):
    event = ChatEventEnvelope(
        run_id=UUID("00000000-0000-0000-0000-000000000009"),
        sequence=1,
        type=event_type,
        payload={"action_id": "a-1", "state": "approved"},
    )
    assert event.type == event_type
    assert event.payload["action_id"] == "a-1"


def test_write_tools_are_marked_as_write_mode():
    assert ProposeScaleWorkloadTool(AsyncMock()).mode == "write"
    assert AgentTool.mode == "read"
