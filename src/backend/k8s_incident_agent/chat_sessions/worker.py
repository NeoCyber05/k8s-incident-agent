"""Durable PostgreSQL-woken maintenance worker for incident closure, adhoc archive, and auto-titling."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from typing import Any, Callable, Protocol
from uuid import uuid4



from k8s_incident_agent.chat_sessions.domain import TitleSource
from k8s_incident_agent.chat_sessions.repository import SessionRepository
from k8s_incident_agent.detection.smart.recovery import SmartRecoveryGate
from k8s_incident_agent.llm.contracts import ResolvedLlm
from k8s_incident_agent.llm.execution import record_attempt, record_response
from k8s_incident_agent.llm.routing import resolve_llm_for_purpose
from k8s_incident_agent.llm.runtime import resolve_llm_for
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.platform_kernel.work_wake import WorkKind
from k8s_incident_agent.platform_kernel.mongo import commit_unit, open_db

logger = get_logger("k8s_incident_agent.chat_sessions.maintenance_worker")

#: How long to defer a smart-detector incident's closure attempt when its
#: ``RecoveryProof`` is ineligible/unknown, so the claim loop does not
#: busy-spin re-claiming it on every maintenance tick.
RECOVERY_PROOF_DEFER_SECONDS = 60


def fallback_title(first_user: str) -> str:
    normalized = " ".join((first_user or "").split())
    if not normalized:
        return "Hội thoại mới"
    return normalized[:79] + "…" if len(normalized) > 80 else normalized


class SessionTitleProvider(Protocol):
    async def generate(self, first_user: str, first_answer: str) -> str:
        ...


class LiteLlmSessionTitleProvider:
    """Uses LiteLLM to generate concise Vietnamese titles from first turn."""

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
        resolved: ResolvedLlm | None = None,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.resolved = resolved
        self.execution_snapshot = resolved.snapshot if resolved else None

    async def generate(self, first_user: str, first_answer: str) -> str:
        import litellm

        bounded_user = (first_user or "")[:2000]
        bounded_answer = (first_answer or "")[:2000]

        messages = [
            {
                "role": "system",
                "content": "Return only one concise Vietnamese investigation title, maximum 80 characters.",
            },
            {
                "role": "user",
                "content": f"User query: {bounded_user}\nAssistant response: {bounded_answer}",
            },
        ]

        connection = self.resolved.connection if self.resolved else await resolve_llm_for(
            model=self.model, api_key=self.api_key, base_url=self.base_url, timeout=self.timeout_seconds
        )
        self.execution_snapshot = record_attempt(self.execution_snapshot)
        response = await litellm.acompletion(
            **connection.completion_kwargs(),
            messages=messages,
            timeout=connection.timeout_seconds,
            max_tokens=60,
            temperature=0.2,
        )
        response_model = getattr(response, "model", None)
        self.execution_snapshot = record_response(
            self.execution_snapshot, str(response_model) if response_model else None
        )
        raw_title = response.choices[0].message.content or ""
        normalized = " ".join(raw_title.split()).strip(" \"'«»")
        return normalized[:80] if normalized else fallback_title(first_user)


from contextlib import asynccontextmanager
from pymongo.asynchronous.database import AsyncDatabase


@dataclass(frozen=True)
class MaintenanceResult:
    closed: int
    archived: int
    titled: int


class ChatSessionMaintenanceWorker:
    def __init__(
        self,
        session_factory: Any = None,
        *,
        db: AsyncDatabase | None = None,
        worker_id: str | None = None,
        title_provider: SessionTitleProvider | None = None,
        lease_seconds: int | None = None,
        max_title_attempts: int | None = None,
        title_retry_seconds: int | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if db is None and isinstance(session_factory, AsyncDatabase):
            db = session_factory
        self.db = db
        self.session_factory = session_factory
        self.worker_id = worker_id or f"cs-worker-{os.getpid()}-{uuid4().hex[:6]}"
        self.title_provider = title_provider or LiteLlmSessionTitleProvider()
        self.lease_seconds = lease_seconds or settings.CHAT_SESSION_MAINTENANCE_LEASE_SECONDS
        self.max_title_attempts = max_title_attempts or settings.CHAT_SESSION_TITLE_MAX_ATTEMPTS
        self.title_retry_seconds = title_retry_seconds or settings.CHAT_SESSION_TITLE_RETRY_SECONDS
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    @asynccontextmanager
    async def _session(self):
        if self.db is not None:
            yield self.db
        elif isinstance(self.session_factory, AsyncDatabase):
            yield self.session_factory
        elif self.session_factory is not None:
            async with open_db(self.session_factory) as session:
                yield session
        else:
            raise RuntimeError("ChatSessionMaintenanceWorker requires either db or session_factory")

    async def _commit(self, session: Any) -> None:
        await commit_unit(session)

    def now(self) -> datetime:
        return self.now_fn()

    async def process_once(self) -> MaintenanceResult:
        now = self.now()
        async with self._session() as session:
            repo = SessionRepository(session)
            await repo.recover_expired_maintenance_claims(now)
            await self._commit(session)

        closures = await self._close_due_incidents(now)
        archives = await self._archive_due_adhoc(now)
        async with self._session() as session:
            if isinstance(session, AsyncDatabase):
                from k8s_incident_agent.chat_sessions.incident_assistant import IncidentAssistantPublisher
                from k8s_incident_agent.telegram_chat.action_integration import reconcile_pending_action_cards

                try:
                    await IncidentAssistantPublisher(session, now_fn=self.now).process_once()
                    await reconcile_pending_action_cards(session)
                except Exception:
                    logger.exception("Failed to publish incident assistant updates; retrying next pass")
        titles = await self._generate_due_titles(now)
        return MaintenanceResult(closed=closures, archived=archives, titled=titles)

    async def _close_due_incidents(self, now: datetime) -> int:
        claimed_count = 0
        while True:
            async with self._session() as session:
                repo = SessionRepository(session)
                claimed = await repo.claim_due_incident_closures(
                    self.worker_id, now, lease_seconds=self.lease_seconds, limit=10
                )
                await self._commit(session)

            if not claimed:
                break

            for incident in claimed:
                if not incident.claim_token:
                    continue

                # Read-only recovery proof, computed OUTSIDE the closure
                # transaction. For a non-smart incident this is a cheap
                # "no_smart_alerts" short-circuit; for a smart-detector
                # incident it reads the smart monitor's own durable state
                # (never live telemetry, never an unrelated health
                # heuristic) before any lock is taken.
                async with self._session() as session:
                    gate = SmartRecoveryGate(session)
                    proof = await gate.check(incident.id, now)

                if proof.is_smart_gated and not proof.eligible:
                    async with self._session() as session:
                        repo = SessionRepository(session)
                        deferred = await repo.defer_incident_closure(
                            incident.id,
                            incident.claim_token,
                            now + timedelta(seconds=RECOVERY_PROOF_DEFER_SECONDS),
                        )
                        await self._commit(session)
                        if deferred:
                            logger.info(
                                "Deferred closure of incident %s pending smart recovery proof (%s)",
                                incident.id,
                                proof.reason,
                            )
                    continue

                async with self._session() as session:
                    repo = SessionRepository(session)
                    closed = await repo.close_incident_atomic(
                        incident.id, incident.claim_token, now, recovery_proof=proof
                    )
                    await self._commit(session)
                    if closed:
                        claimed_count += 1
                        logger.info("Closed recovered incident %s", incident.id)

        return claimed_count

    async def _archive_due_adhoc(self, now: datetime) -> int:
        archived_count = 0
        while True:
            async with self._session() as session:
                repo = SessionRepository(session)
                claimed = await repo.claim_due_archives(
                    self.worker_id, now, lease_seconds=self.lease_seconds, limit=10
                )
                await self._commit(session)

            if not claimed:
                break

            for sess in claimed:
                if not sess.claim_token:
                    continue
                async with self._session() as session:
                    repo = SessionRepository(session)
                    done = await repo.complete_archive(sess.id, sess.claim_token, now)
                    await self._commit(session)
                    if done:
                        archived_count += 1
                        logger.info("Archived inactive ad-hoc session %s", sess.id)

        return archived_count

    async def _generate_due_titles(self, now: datetime) -> int:
        titled_count = 0
        while True:
            async with self._session() as session:
                repo = SessionRepository(session)
                claimed = await repo.claim_pending_titles(
                    self.worker_id, now, lease_seconds=self.lease_seconds, limit=10
                )
                await self._commit(session)

            if not claimed:
                break

            for sess in claimed:
                if not sess.claim_token:
                    continue
                async with self._session() as session:
                    repo = SessionRepository(session)
                    first_user, first_answer = await repo.get_first_turn(sess.id)

                first_user_text = first_user or "Hội thoại"
                first_answer_text = first_answer or ""

                title_provider = self.title_provider
                try:
                    if isinstance(self.title_provider, LiteLlmSessionTitleProvider):
                        async with self._session() as session:
                            resolved = await resolve_llm_for_purpose("assistant", db=session)
                        title_provider = LiteLlmSessionTitleProvider(resolved=resolved)
                    generated_title = await title_provider.generate(
                        first_user_text, first_answer_text
                    )
                    clean_title = (generated_title or fallback_title(first_user_text)).strip()[:80]
                    execution = getattr(title_provider, "execution_snapshot", None)
                    async with self._session() as session:
                        repo = SessionRepository(session)
                        success = await repo.complete_title(
                            sess.id,
                            sess.claim_token,
                            title=clean_title,
                            source=TitleSource.LLM,
                            now=now,
                            llm_title_execution=execution.model_dump(mode="json") if execution else None,
                        )
                        await self._commit(session)
                        if success:
                            titled_count += 1
                            logger.info("Generated title for session %s: %s", sess.id, clean_title)
                except Exception as exc:
                    logger.warning("Failed to generate title for session %s (%s)", sess.id, type(exc).__name__)
                    execution = getattr(title_provider, "execution_snapshot", None)
                    async with self._session() as session:
                        repo = SessionRepository(session)
                        fb = fallback_title(first_user_text)
                        await repo.retry_title(
                            session_id=sess.id,
                            claim_token=sess.claim_token,
                            now=now,
                            error_code="TITLE_GENERATION_FAILED",
                            max_attempts=self.max_title_attempts,
                            retry_delay_seconds=self.title_retry_seconds,
                            fallback_title=fb,
                            llm_title_execution=execution.model_dump(mode="json") if execution else None,
                        )
                        await self._commit(session)

        return titled_count

    async def run_loop(
        self,
        poll_interval_seconds: float | None = None,
        wake_listener: Any | None = None,
    ) -> None:
        interval = (
            poll_interval_seconds
            or getattr(settings, "CHAT_SESSION_MAINTENANCE_POLL_INTERVAL_SECONDS", 15.0)
        )
        logger.info("Starting chat session maintenance worker loop (%s)", self.worker_id)
        while True:
            try:
                result = await self.process_once()
                if result.closed > 0 or result.archived > 0 or result.titled > 0:
                    continue

                if wake_listener is not None:
                    try:
                        woken_kinds = await wake_listener.wait(timeout_seconds=interval)
                        if woken_kinds and WorkKind.CHAT_SESSION not in woken_kinds:
                            continue
                    except Exception:
                        await asyncio.sleep(interval)
                else:
                    await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Chat session maintenance worker iteration error")
                await asyncio.sleep(interval)
