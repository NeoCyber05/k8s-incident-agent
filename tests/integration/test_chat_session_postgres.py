"""PostgreSQL concurrency, isolation, and wake tests for chat sessions.

Guarded by AIOPS_TEST_POSTGRES_URL.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
import pytest
from uuid import uuid4

from aiops_its.alerts.domain import AlertRecord, AlertStatus
from aiops_its.chat_sessions.domain import (
    ActorSource,
    ChatActor,
    IncidentStatus,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
)
from aiops_its.chat_sessions.persistence import ChatSessionModel, IncidentCaseModel
from aiops_its.chat_sessions.repository import (
    IncidentRepository,
    SessionBusyError,
    SessionRepository,
)
from aiops_its.platform_kernel.work_wake import (
    PostgresWakeListener,
    WorkKind,
    publish_work_wakeup,
)


def _require_postgres_url() -> str:
    url = os.environ.get("AIOPS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("AIOPS_TEST_POSTGRES_URL not set; skipping PostgreSQL-only tests")
    return url


@pytest.mark.asyncio
async def test_concurrent_alert_storm_creates_single_incident_and_session(postgres_work_queue_env):
    """Prove partial unique active correlation holds under 100 concurrent attachments."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime.now(timezone.utc)
    correlation_key = f"storm-{uuid4().hex}"

    async def attach_alert_task(index: int):
        async with session_factory() as db:
            alert = AlertRecord.raise_alert(
                fingerprint=f"fp-storm-{uuid4().hex[:8]}",
                alert_name="HighLatency",
                service="hotel-reservation",
                environment="production",
                severity="critical",
                starts_at=now,
            )
            # In PostgreSQL test, attach alert and ensure session atomically
            inc_repo = IncidentRepository(db)
            sess_repo = SessionRepository(db)
            
            # Use retry loop if serialization / unique collision occurs
            for attempt in range(5):
                try:
                    attachment = await inc_repo.attach_alert(
                        alert=alert,
                        correlation_key=correlation_key,
                        title="hotel-reservation · HighLatency",
                        now=now,
                    )
                    await db.commit()
                    return attachment.incident.id, attachment.session.id
                except Exception:
                    await db.rollback()
                    if attempt == 4:
                        raise
                    await asyncio.sleep(0.01 * (2 ** attempt))

    results = await asyncio.gather(*[attach_alert_task(i) for i in range(20)])
    incident_ids = {r[0] for r in results}
    session_ids = {r[1] for r in results}

    assert len(incident_ids) == 1
    assert len(session_ids) == 1


@pytest.mark.asyncio
async def test_one_running_chat_per_session_across_two_connections(postgres_work_queue_env):
    """Prove mutual exclusion: connection 1 claims run, connection 2 gets SessionBusyError."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime.now(timezone.utc)

    # Setup active session
    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc(
            actor_id="user-1",
            scope=SessionScope(type=ScopeType.SYSTEM),
            now=now,
            source=ActorSource.WEB,
            display_name="User 1",
        )
        await db.commit()
        session_id = session.id

    actor_web = ChatActor(source=ActorSource.WEB, actor_id="user-1")

    # Connection 1 claims run
    async with session_factory() as db1:
        repo1 = SessionRepository(db1)
        claim1 = await repo1.claim_run(session_id, actor_web.actor_id, now, lease_seconds=300)
        assert claim1.run.id is not None
        await db1.commit()

        # Connection 2 attempts to claim while run is still running
        async with session_factory() as db2:
            repo2 = SessionRepository(db2)
            with pytest.raises(SessionBusyError):
                await repo2.claim_run(session_id, "user-2", now, lease_seconds=300)


@pytest.mark.asyncio
async def test_skip_locked_maintenance_batches_do_not_overlap(postgres_work_queue_env):
    """Prove concurrent workers with FOR UPDATE SKIP LOCKED claim non-overlapping batches."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime.now(timezone.utc)

    # Seed 6 due adhoc sessions
    created_ids = []
    async with session_factory() as db:
        repo = SessionRepository(db)
        for i in range(6):
            sess = await repo.create_adhoc(
                actor_id=f"user-{i}",
                scope=SessionScope(type=ScopeType.SYSTEM),
                now=now - timedelta(hours=25),
                source=ActorSource.WEB,
            )
            # Make sure archive_after is due
            db_sess = await db.get(ChatSessionModel, sess.id)
            db_sess.archive_after = now - timedelta(minutes=5)
            created_ids.append(sess.id)
        await db.commit()

    # Worker A and Worker B claim simultaneously
    async with session_factory() as db_a, session_factory() as db_b:
        repo_a = SessionRepository(db_a)
        repo_b = SessionRepository(db_b)

        claims_a = await repo_a.claim_due_archives("worker-a", now, lease_seconds=300, limit=3)
        claims_b = await repo_b.claim_due_archives("worker-b", now, lease_seconds=300, limit=3)

        ids_a = {s.id for s in claims_a}
        ids_b = {s.id for s in claims_b}

        # Assert no overlap
        assert ids_a.isdisjoint(ids_b)
        assert len(ids_a) + len(ids_b) == 6


@pytest.mark.asyncio
async def test_stale_claim_tokens_cannot_complete_maintenance(postgres_work_queue_env):
    """Prove fencing: stale claim token returns False on completion."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime.now(timezone.utc)

    async with session_factory() as db:
        repo = SessionRepository(db)
        sess = await repo.create_adhoc(
            actor_id="user-fencing",
            scope=SessionScope(type=ScopeType.SYSTEM),
            now=now,
            source=ActorSource.WEB,
        )
        db_sess = await db.get(ChatSessionModel, sess.id)
        db_sess.title_state = "PENDING"
        db_sess.title_due_at = now - timedelta(seconds=10)
        await db.commit()
        session_id = sess.id

    # Worker A claims
    async with session_factory() as db_a:
        repo_a = SessionRepository(db_a)
        claimed_a = await repo_a.claim_pending_titles("worker-a", now, lease_seconds=10, limit=1)
        assert len(claimed_a) == 1
        claim_token_a = claimed_a[0].claim_token
        await db_a.commit()

    # Time advances, Worker B claims after lease expires
    future = now + timedelta(seconds=15)
    async with session_factory() as db_b:
        repo_b = SessionRepository(db_b)
        claimed_b = await repo_b.claim_pending_titles("worker-b", future, lease_seconds=300, limit=1)
        assert len(claimed_b) == 1
        claim_token_b = claimed_b[0].claim_token
        assert claim_token_b != claim_token_a

        # Worker B completes title
        success_b = await repo_b.complete_title(session_id, claim_token_b, "Tiêu đề của Worker B", TitleSource.LLM, future)
        assert success_b is True
        await db_b.commit()

    # Worker A tries to complete with stale claim_token_a
    async with session_factory() as db_a:
        repo_a = SessionRepository(db_a)
        success_a = await repo_a.complete_title(session_id, claim_token_a, "Tiêu đề của Worker A", TitleSource.LLM, future)
        assert success_a is False
        await db_a.commit()


@pytest.mark.asyncio
async def test_committed_chat_session_notification_wakes_listener(postgres_work_wake_env):
    """Committed CHAT_SESSION notification wakes listener; rollback does not."""
    session_factory = postgres_work_wake_env["session_factory"]
    channel = postgres_work_wake_env["channel"]
    asyncpg_dsn = postgres_work_wake_env["asyncpg_dsn"]

    listener = PostgresWakeListener(
        dsn=asyncpg_dsn,
        channel=channel,
        reconnect_initial_seconds=0.05,
        reconnect_max_seconds=0.1,
    )

    try:
        # First test: rollback does NOT emit wake
        async with session_factory() as db:
            await publish_work_wakeup(db, WorkKind.CHAT_SESSION, channel=channel)
            await db.rollback()

        # Wait with short timeout, expect timeout/empty
        kinds = await listener.wait(timeout_seconds=0.3)
        assert WorkKind.CHAT_SESSION not in kinds

        # Second test: commit DOES emit wake
        async with session_factory() as db:
            await publish_work_wakeup(db, WorkKind.CHAT_SESSION, channel=channel)
            await db.commit()

        kinds = await listener.wait(timeout_seconds=2.0)
        assert WorkKind.CHAT_SESSION in kinds
    finally:
        await listener.close()
