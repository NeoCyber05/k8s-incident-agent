from __future__ import annotations

import json

import pytest

from k8s_incident_agent.agent.chat.provider import FakeChatModelProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision, ChatRequest
from k8s_incident_agent.agent.chat.service import ChatRunService
from k8s_incident_agent.agent.tools import ToolResult


class Registry:
    def get(self, name):
        return object() if name == "query_prometheus" else None

    def to_llm_tools(self):
        return [{"type": "function", "function": {"name": "query_prometheus"}}]

    async def execute(self, name, **kwargs):
        return ToolResult(status="success", summary="Metric query completed")


@pytest.mark.asyncio
async def test_service_stream_emits_ordered_sse_frames():
    provider = FakeChatModelProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Mình sẽ kiểm tra metric.",
                tool_calls=[{"id": "call-1", "name": "query_prometheus", "arguments": {}}],
            ),
            ChatDecision(kind="respond", message="Đã kiểm tra xong."),
        ]
    )
    service = ChatRunService(provider=provider, tool_registry=Registry())

    frames = [
        chunk
        async for chunk in service.stream(
            ChatRequest(target_id="hotel-reservation", message="Kiểm tra CPU")
        )
    ]
    events = [chunk.decode("utf-8").splitlines()[0].removeprefix("event: ") for chunk in frames]
    sequences = [json.loads(chunk.decode("utf-8").split("data: ", 1)[1])['sequence'] for chunk in frames]

    assert events == [
        "run_started",
        "agent_message",
        "tool_started",
        "tool_completed",
        "answer_started",
        "answer_delta",
        "run_completed",
    ]
    assert sequences == sorted(sequences)


@pytest.mark.asyncio
async def test_service_events_emits_typed_ordered_envelopes():
    provider = FakeChatModelProvider(
        [ChatDecision(kind="respond", message="Hệ thống đang hoạt động bình thường.")]
    )
    service = ChatRunService(provider=provider, tool_registry=Registry())

    events = [
        event
        async for event in service.events(
            ChatRequest(target_id="hotel-reservation", message="Kiểm tra hệ thống")
        )
    ]

    assert all(event.__class__.__name__ == "ChatEventEnvelope" for event in events)
    assert [event.type for event in events] == [
        "run_started",
        "answer_started",
        "answer_delta",
        "run_completed",
    ]
    assert [event.sequence for event in events] == [1, 2, 3, 4]
