"""Integration tests for target-aware Web Chat."""

from __future__ import annotations

from unittest.mock import AsyncMock
import pytest
from pydantic import ValidationError

from k8s_incident_agent.agent.chat.provider import ChatModelProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision, ChatRequest
from k8s_incident_agent.agent.chat.service import ChatRunService
from k8s_incident_agent.targets.models import (
    OperationalTargetContext,
    TargetEndpoint,
    TargetWorkloadSummary,
)
from k8s_incident_agent.targets.resolver import OperationalTargetResolver
from pydantic import AnyHttpUrl


class MockProvider:
    async def decide(self, messages, tools, *, require_tool=False):
        return ChatDecision(kind="respond", message="Target inspected successfully.")

    async def stream_answer(self, messages):
        yield "Target inspected successfully."


@pytest.fixture
def mock_resolver() -> OperationalTargetResolver:
    resolver = AsyncMock(spec=OperationalTargetResolver)
    resolver.resolve.side_effect = lambda target_id: OperationalTargetContext(
        target_id=target_id,
        application_id=target_id,
        cluster="kind-kind",
        namespace=f"test-{target_id}",
        frontend_url=AnyHttpUrl("http://127.0.0.1:32010"),
        telemetry_source_id="aiopslab-cluster",
        service_ids=("frontend", "web"),
        observed_state="READY",
        observed_at="2026-09-14T00:00:00Z",
        target_generation=f"gen-{target_id}-1",
        allowed_operations=frozenset({"inspect", "start_scenario", "recover"}),
    )
    return resolver


def test_chat_request_requires_target():
    # Omitting target_id must raise ValidationError
    with pytest.raises(ValidationError):
        ChatRequest(message="Kiểm tra lỗi", history=[])  # type: ignore[call-arg]

    # Empty target_id must also raise ValidationError
    with pytest.raises(ValidationError):
        ChatRequest(target_id="   ", message="Kiểm tra lỗi", history=[])


@pytest.mark.asyncio
async def test_chat_tool_registry_is_bound_to_requested_target(mock_resolver):
    service = ChatRunService(
        provider=MockProvider(),
        target_resolver=mock_resolver,
    )
    events = [
        event
        async for event in service.events(
            ChatRequest(target_id="social-network", message="Kiểm tra service", history=[])
        )
    ]

    started = next(event for event in events if event.type == "run_started")
    assert started.payload["target_id"] == "social-network"
    assert started.payload["message"] == "Kiểm tra service"

    completed = next(event for event in events if event.type == "run_completed")
    assert completed.payload["status"] == "completed"
