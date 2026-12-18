"""Session-aware chat orchestration with server-owned history and durable events."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from typing import Any
from uuid import UUID, uuid4



from k8s_incident_agent.agent.chat.graph import run_chat_graph
from k8s_incident_agent.agent.chat.provider import ChatModelProvider, LiteLlmChatProvider
from k8s_incident_agent.agent.chat.schemas import ChatEventEnvelope
from k8s_incident_agent.agent.chat.service import _SessionActionGateway
from k8s_incident_agent.chat_sessions.context import ResolvedSessionContext, SessionContextBuilder
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    ChatActor,
    ChatHistoryMessage,
    ChatMessage,
    ChatRun,
    ChatRunState,
    ChatSession,
    MessageRole,
    SessionKind,
    TitleState,
)
from k8s_incident_agent.chat_sessions.repository import SessionRepository
from k8s_incident_agent.llm.routing import resolve_llm_for_purpose
from k8s_incident_agent.llm.contracts import ResolvedLlm
from k8s_incident_agent.platform_kernel.work_wake import WorkKind, publish_work_wakeup
from k8s_incident_agent.platform_kernel.mongo import commit_unit, open_db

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


@dataclass(frozen=True)
class PreparedChatRun:
    session: ChatSession
    run: ChatRun
    actor: ChatActor
    message: str
    history: list[ChatHistoryMessage]
    user_message: ChatMessage
    context: ResolvedSessionContext
    provider: ChatModelProvider | None = None
    resolved_llm: ResolvedLlm | None = None


class DurableSequencedEventSink:
    """Synchronous sink passed into run_chat_graph; puts events into an async queue."""

    def __init__(
        self,
        session_id: str,
        run_id: str,
        actor: ChatActor,
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None],
    ) -> None:
        self.session_id = session_id
        self.run_id = run_id
        self.actor = actor
        self.queue = queue

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        self.queue.put_nowait((event_type, payload))


class _RunsAccessor:
    def __init__(self, session_factory: Any) -> None:
        self.session_factory = session_factory

    async def state_for_session(self, session_id: str) -> ChatRunState | None:
        async with open_db(self.session_factory) as db:
            if hasattr(db, "chat_runs"):
                doc = await db.chat_runs.find_one(
                    {"session_id": str(session_id)},
                    sort=[("created_at", -1)],
                )
                if doc is not None:
                    return ChatRunState(doc["state"])
            return None


class SessionChatService:
    """Orchestrates session validation, leased run claims, context building, and execution."""

    def __init__(
        self,
        session_factory: Any,
        context_builder: SessionContextBuilder,
        provider: ChatModelProvider | None = None,
        lease_seconds: int = 300,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.context_builder = context_builder
        self.provider = provider or LiteLlmChatProvider()
        self._provider_injected = provider is not None
        self.lease_seconds = lease_seconds
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self.runs = _RunsAccessor(session_factory)

    def now(self) -> datetime:
        return self.now_fn()

    async def prepare(self, session_id: str, actor: ChatActor, message: str) -> PreparedChatRun:
        """Validate session, claim execution token, record user message, and build context."""
        async with open_db(self.session_factory) as db:
            repository = SessionRepository(db)
            session = await repository.require_writable(session_id, actor)
            session = await repository.get(session_id, for_update=True) or session
            resolved_llm = None
            run_provider: ChatModelProvider = self.provider
            if not self._provider_injected:
                resolved_llm = await resolve_llm_for_purpose(
                    "assistant",
                    session_selection=session.llm_selection,
                    session_revision=session.llm_selection_revision,
                    db=db,
                )
                run_provider = LiteLlmChatProvider(resolved=resolved_llm)
            claim = await repository.claim_run(session_id, actor.actor_id, self.now(), self.lease_seconds)
            claim.run.llm_execution = resolved_llm.snapshot.model_dump(mode="json") if resolved_llm else None
            if claim.run.llm_execution is not None:
                await db.chat_runs.update_one(
                    {"_id": claim.run.id}, {"$set": {"llm_execution": claim.run.llm_execution}}
                )
            history = await repository.load_history(session_id, limit=20)
            user_message = await repository.add_user_message(
                session, claim.run.id, actor, message, self.now()
            )
            await commit_unit(db)

        correlations = {
            "session_id": session.id,
            "chat_run_id": claim.run.id,
            "message_id": user_message.id,
        }
        if session.incident_id is not None:
            correlations["incident_id"] = session.incident_id

        action_gateway = _SessionActionGateway(self.session_factory, correlations)
        try:
            context = await self.context_builder.build(session, message, action_gateway)
        except Exception:
            await self._finish_run(
                claim.run.id,
                claim.run.claim_token,
                ChatRunState.FAILED,
                error_code="SESSION_CONTEXT_FAILED",
            )
            raise

        return PreparedChatRun(session, claim.run, actor, message, history, user_message, context, run_provider, resolved_llm)

    async def _finish_run(
        self,
        run_id: str,
        claim_token: str,
        state: ChatRunState,
        error_code: str | None = None,
        llm_execution: dict[str, Any] | None = None,
    ) -> bool:
        async with open_db(self.session_factory) as db:
            repo = SessionRepository(db)
            success = await repo.finish_run(
                run_id=run_id,
                claim_token=claim_token,
                state=state,
                now=self.now(),
                error_code=error_code,
                llm_execution=llm_execution,
            )
            if success:
                await commit_unit(db)
            return success

    async def events(self, prepared: PreparedChatRun) -> AsyncIterator[ChatEventEnvelope]:
        """Execute graph in background task, persist each public event in order, and stream."""
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        sink = DurableSequencedEventSink(
            prepared.session.id,
            prepared.run.id,
            prepared.actor,
            queue,
        )

        formatted_history = [
            {"role": item.role.lower(), "content": item.content}
            for item in prepared.history
        ]

        async def run_worker() -> dict[str, Any]:
            sink.emit(
                "run_started",
                {
                    "session_id": prepared.session.id,
                    "message": prepared.message,
                    "llm_execution": self._execution_payload(prepared.provider),
                },
            )
            try:
                state = await run_chat_graph(
                    prepared.message,
                    formatted_history,
                    prepared.provider or self.provider,
                    prepared.context.tool_registry,
                    sink,
                    run_id=prepared.run.id,
                    target_context=prepared.context.target_context,
                    session_context=prepared.context.system_context,
                )
                sink.emit("run_completed", {
                    "status": "completed",
                    "llm_execution": self._execution_payload(prepared.provider),
                })
                return state
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                sink.emit("error", {"message": str(exc)[:_MAX_TEXT], "code": "CHAT_RUN_FAILED"})
                raise
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(run_worker())

        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event_type, payload = item

                # Persist event to database to obtain session-global sequence
                async with open_db(self.session_factory) as db:
                    repo = SessionRepository(db)
                    persisted = await repo.append_event(
                        session_id=prepared.session.id,
                        run_id=prepared.run.id,
                        event_type=event_type,
                        payload=_sanitize(payload),
                        actor_source=prepared.actor.source,
                        actor_id=prepared.actor.actor_id,
                        now=self.now(),
                    )
                    await commit_unit(db)

                envelope = ChatEventEnvelope(
                    session_id=UUID(prepared.session.id),
                    run_id=UUID(prepared.run.id),
                    sequence=persisted.sequence,
                    timestamp=persisted.created_at,
                    type=event_type,
                    payload=persisted.payload,
                )
                yield envelope

            # Task completion handling
            result_state = await task
            final_answer = str(result_state.get("final_answer") or "").strip()
            if not final_answer and isinstance(result_state.get("decision"), object):
                final_answer = getattr(result_state["decision"], "message", "")

            async with open_db(self.session_factory) as db:
                repo = SessionRepository(db)
                if final_answer:
                    assistant_msg = ChatMessage(
                        id=str(uuid4()),
                        session_id=prepared.session.id,
                        run_id=prepared.run.id,
                        role=MessageRole.ASSISTANT,
                        actor_source=ActorSource.AGENT,
                        actor_id="assistant",
                        actor_display_name="Operations Assistant",
                        content=final_answer,
                        created_at=self.now(),
                    )
                    await repo.append_message(assistant_msg)

                # Set title_state=PENDING for first assistant message in adhoc session
                if prepared.session.kind is SessionKind.ADHOC:
                    # The maintenance worker picks PENDING titles up from its change stream.
                    await db.chat_sessions.update_one(
                        {"_id": prepared.session.id, "title_state": TitleState.NOT_REQUIRED.value},
                        {"$set": {"title_state": TitleState.PENDING.value, "title_available_at": self.now()}},
                    )

                await commit_unit(db)

            await self._finish_run(
                prepared.run.id,
                prepared.run.claim_token,
                ChatRunState.COMPLETED,
                llm_execution=self._execution_payload(prepared.provider),
            )

        except (asyncio.CancelledError, GeneratorExit):
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await self._finish_run(
                prepared.run.id,
                prepared.run.claim_token,
                ChatRunState.CANCELLED,
                llm_execution=self._execution_payload(prepared.provider),
            )
            raise
        except Exception:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await self._finish_run(
                prepared.run.id,
                prepared.run.claim_token,
                ChatRunState.FAILED,
                error_code="CHAT_RUN_FAILED",
                llm_execution=self._execution_payload(prepared.provider),
            )
            raise

    @staticmethod
    def _execution_payload(provider: ChatModelProvider | None) -> dict[str, Any] | None:
        snapshot = getattr(provider, "execution_snapshot", None) if provider else None
        return snapshot.model_dump(mode="json") if snapshot is not None else None

    @staticmethod
    def _encode(event: ChatEventEnvelope) -> bytes:
        return (
            f"event: {event.type}\n"
            f"data: {json.dumps(event.model_dump(mode='json'), ensure_ascii=False)}\n\n"
        ).encode("utf-8")

    async def stream(self, prepared: PreparedChatRun) -> AsyncIterator[bytes]:
        """Encode public event timeline as Server-Sent Events."""
        async for event in self.events(prepared):
            yield self._encode(event)
