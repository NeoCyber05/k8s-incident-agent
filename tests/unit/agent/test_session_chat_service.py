"""Unit tests for SessionChatService execution, server-owned history, and cancellation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4
import pytest
from tests.mongo_seed import flush
from k8s_incident_agent.agent.chat.provider import FakeChatModelProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision
from k8s_incident_agent.agent.tools import ToolRegistry, ToolResult
from k8s_incident_agent.agent.tools.actions import ProposeScaleWorkloadTool
from k8s_incident_agent.chat_sessions import persistence as chat_session_persistence
from k8s_incident_agent.chat_sessions.context import ResolvedSessionContext, SessionContextBuilder
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    ChatActor,
    ChatMessage,
    ChatRunState,
    MessageRole,
    ScopeType,
    SessionScope,
)
from k8s_incident_agent.chat_sessions.persistence import ChatSessionModel
from k8s_incident_agent.chat_sessions.repository import SessionRepository
from k8s_incident_agent.chat_sessions.service import SessionChatService
from k8s_incident_agent.targets.models import OperationalTargetContext

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)
WEB_ACTOR = ChatActor(source=ActorSource.WEB, actor_id="web-operator")


class RepositoriesFixture:
    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.messages = self._Messages(session_factory)
        self.events = self._Events(session_factory)

    class _Messages:
        def __init__(self, session_factory):
            self.session_factory = session_factory

        async def add(
            self,
            session_id: str,
            role: str,
            content: str,
            actor_source: str,
            actor_id: str,
            created_at: datetime | None = None,
        ):
            async with self.session_factory() as db:
                repo = SessionRepository(db)
                msg = ChatMessage(
                    id=str(uuid4()),
                    session_id=session_id,
                    role=MessageRole(role),
                    actor_source=ActorSource(actor_source),
                    actor_id=actor_id,
                    content=content,
                    created_at=created_at or NOW,
                )
                await repo.append_message(msg)
                await flush(db)

    class _Events:
        def __init__(self, session_factory):
            self.session_factory = session_factory

        async def count(self, session_id: str) -> int:
            async with self.session_factory() as db:
                return await db.chat_session_events.count_documents({"session_id": session_id})


class ActionRepositoryFixture:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def count(self) -> int:
        async with self.session_factory() as db:
            return await db.action_requests.count_documents({})


@pytest.fixture
async def session_factory(mongo_session_factory):
    assert chat_session_persistence.ChatSessionModel.__tablename__ == "chat_session"
    yield mongo_session_factory


@pytest.fixture
def repositories(session_factory):
    return RepositoriesFixture(session_factory)


@pytest.fixture
def action_repository(session_factory):
    return ActionRepositoryFixture(session_factory)


@pytest.mark.asyncio
async def test_events_use_server_history_and_persist_public_timeline(session_factory, repositories):
    provider = FakeChatModelProvider(
        [
            ChatDecision(kind="respond", message="Đây là câu trả lời."),
        ],
        answer="Đây là câu trả lời.",
    )

    context_builder = AsyncMock(spec=SessionContextBuilder)
    target_context = OperationalTargetContext(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        cluster="kind-kind",
        namespace="hotel-app",
        frontend_url="http://hotel.example.com",
        telemetry_source_id="aiopslab-cluster",
        service_ids=("hotel-frontend",),
        observed_state="HEALTHY",
        observed_at=NOW,
        target_generation="generation-1",
        allowed_operations=frozenset({"scale_workload", "restart_workload"}),
    )
    context_builder.build.return_value = ResolvedSessionContext(
        system_context="Hotel reservation system context",
        target_context=target_context,
        tool_registry=ToolRegistry(),
    )

    service = SessionChatService(session_factory, context_builder, provider=provider)

    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)
        await flush(db)
    session_id = session.id

    await repositories.messages.add(
        session_id, "USER", "first", "WEB", "web-operator", created_at=NOW
    )
    await repositories.messages.add(
        session_id, "ASSISTANT", "answer", "AGENT", "assistant", created_at=NOW + timedelta(seconds=1)
    )

    prepared = await service.prepare(session_id, WEB_ACTOR, "next")
    events = [event async for event in service.events(prepared)]

    assert service.provider.messages[0:2] == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "answer"},
    ]
    assert [event.sequence for event in events] == sorted(event.sequence for event in events)
    assert await repositories.events.count(session_id) == len(events) + 1


@pytest.mark.asyncio
async def test_disconnect_marks_run_cancelled_without_cancelling_action(
    session_factory, action_repository
):
    provider = FakeChatModelProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Proposing scale",
                tool_calls=[
                    {
                        "id": "call-action-1",
                        "name": "scale_workload",
                        "arguments": {"replicas": 3, "workload": "hotel-frontend"},
                    }
                ],
            ),
            ChatDecision(kind="respond", message="Action proposed."),
        ],
        answer="Action proposed.",
    )

    target_context = OperationalTargetContext(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        cluster="kind-kind",
        namespace="hotel-app",
        frontend_url="http://hotel.example.com",
        telemetry_source_id="aiopslab-cluster",
        service_ids=("hotel-frontend",),
        observed_state="HEALTHY",
        observed_at=NOW,
        target_generation="generation-1",
        allowed_operations=frozenset({"scale_workload", "restart_workload"}),
    )

    class CustomContextBuilder(SessionContextBuilder):
        async def build(self, session, message, action_service=None):
            registry = ToolRegistry()
            if action_service is not None:
                registry.register(ProposeScaleWorkloadTool(action_service, context=target_context))
            return ResolvedSessionContext(
                system_context="Target context",
                target_context=target_context,
                tool_registry=registry,
            )

    context_builder = CustomContextBuilder(session_factory)
    service = SessionChatService(session_factory, context_builder, provider=provider)

    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)
        await flush(db)
    session_id = session.id

    prepared = await service.prepare(session_id, WEB_ACTOR, "restart after approval")
    stream = service.events(prepared)

    async for event in stream:
        if event.type == "action_proposed":
            break
    await stream.aclose()

    assert await service.runs.state_for_session(session_id) is ChatRunState.CANCELLED
    assert await action_repository.count() == 1
