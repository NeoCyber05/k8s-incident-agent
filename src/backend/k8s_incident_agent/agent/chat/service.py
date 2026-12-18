"""Run-scoped event sequencing and SSE framing for the chat graph."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

AsyncSession = Any
async_sessionmaker = Any

from k8s_incident_agent.agent.chat.graph import run_chat_graph
from k8s_incident_agent.agent.chat.provider import ChatModelProvider, LiteLlmChatProvider
from k8s_incident_agent.agent.chat.schemas import ChatEventEnvelope, ChatRequest
from k8s_incident_agent.agent.skills.activation import build_chat_skill_runtime
from k8s_incident_agent.agent.tools import build_default_tool_registry
from k8s_incident_agent.agent.tools.load_skill import LoadSkillTool
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import open_db


class _SessionActionGateway:
    """Open a short-lived session for each assistant proposal, binding correlations."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        correlation_ids: dict[str, str] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.correlation_ids = dict(correlation_ids or {})

    async def propose(self, **kwargs: Any):
        supplied = dict(kwargs.pop("source_correlation_ids", {}) or {})
        supplied.update(self.correlation_ids)
        kwargs["source_correlation_ids"] = supplied
        from k8s_incident_agent.telegram_chat.action_integration import build_runtime_action_service

        async with open_db(self.session_factory) as session:
            return await build_runtime_action_service(session).propose(**kwargs)

_SENSITIVE_KEY = re.compile(r"(token|secret|password|authorization|api[_-]?key|credential)", re.I)
_MAX_TEXT = 512


def _sanitize(value: Any, *, key: str = "") -> Any:
    if _SENSITIVE_KEY.search(key):
        return "[redacted]"
    if isinstance(value, str):
        return value[:_MAX_TEXT]
    if isinstance(value, dict):
        return {str(k): _sanitize(v, key=str(k)) for k, v in list(value.items())[:32]}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in list(value)[:32]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:_MAX_TEXT]


class SequencedEventSink:
    def __init__(self, run_id: str, queue: asyncio.Queue[ChatEventEnvelope | None]) -> None:
        self.run_id = UUID(run_id)
        self.queue = queue
        self.sequence = 0

    def emit(self, event_type: str, payload: dict[str, Any]) -> ChatEventEnvelope:
        self.sequence += 1
        event = ChatEventEnvelope(
            run_id=self.run_id,
            sequence=self.sequence,
            timestamp=datetime.now(timezone.utc),
            type=event_type,
            payload=_sanitize(payload),
        )
        self.queue.put_nowait(event)
        return event


class ChatRunService:
    def __init__(
        self,
        provider: ChatModelProvider | None = None,
        tool_registry: Any | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        *,
        max_iterations: int = 5,
        target_resolver: Any | None = None,
    ) -> None:
        self.provider = provider or LiteLlmChatProvider()
        self.session_factory = session_factory
        self.custom_tool_registry = tool_registry
        from k8s_incident_agent.targets.resolver import OperationalTargetResolver
        self.target_resolver = target_resolver or OperationalTargetResolver()
        if tool_registry is None:
            action_service = (
                _SessionActionGateway(session_factory) if session_factory is not None else None
            )
            tool_registry = build_default_tool_registry(
                session_factory=session_factory,
                action_service=action_service,
                target_resolver=self.target_resolver,
            )
        self.tool_registry = tool_registry
        self.max_iterations = max_iterations
        self.skill_runtime = None
        if settings.AGENT_SKILL_ACTIVATION:
            self.skill_runtime = build_chat_skill_runtime(tool_registry)
            if self.skill_runtime is not None and self.skill_runtime.skills:
                if self.tool_registry.get("load_skill") is None:
                    self.tool_registry.register(LoadSkillTool(self.skill_runtime.skills.values()))

    @staticmethod
    def _encode(event: ChatEventEnvelope) -> bytes:
        return (
            f"event: {event.type}\n"
            f"data: {json.dumps(event.model_dump(mode='json'), ensure_ascii=False)}\n\n"
        ).encode("utf-8")

    async def events(self, request: ChatRequest) -> AsyncIterator[ChatEventEnvelope]:
        """Yield the transport-neutral public event timeline for one chat run."""
        queue: asyncio.Queue[ChatEventEnvelope | None] = asyncio.Queue()
        run_id = str(uuid4())
        sink = SequencedEventSink(run_id, queue)

        async def run() -> None:
            sink.emit("run_started", {"target_id": request.target_id, "message": request.message})
            try:
                target_context = await self.target_resolver.resolve(request.target_id)
                if self.custom_tool_registry is not None:
                    active_registry = self.custom_tool_registry
                else:
                    action_service = (
                        _SessionActionGateway(self.session_factory)
                        if self.session_factory is not None
                        else None
                    )
                    from k8s_incident_agent.agent.tools import build_target_tool_registry
                    active_registry = build_target_tool_registry(
                        context=target_context,
                        session_factory=self.session_factory,
                        action_service=action_service,
                        target_resolver=self.target_resolver,
                    )
                    if self.skill_runtime is not None and self.skill_runtime.skills:
                        if active_registry.get("load_skill") is None:
                            active_registry.register(LoadSkillTool(self.skill_runtime.skills.values()))

                await run_chat_graph(
                    request.message,
                    [item.model_dump() for item in request.history],
                    self.provider,
                    active_registry,
                    sink,
                    run_id=run_id,
                    max_iterations=self.max_iterations,
                    skill_runtime=self.skill_runtime,
                    target_context=target_context,
                )
                sink.emit("run_completed", {"status": "completed"})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                sink.emit("error", {"message": str(exc)[:_MAX_TEXT], "code": "CHAT_RUN_FAILED"})
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(run())
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield event
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def stream(self, request: ChatRequest) -> AsyncIterator[bytes]:
        """Encode the shared public event timeline as Server-Sent Events."""
        async for event in self.events(request):
            yield self._encode(event)
