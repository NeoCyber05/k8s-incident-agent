from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.chat_sessions.domain import (
    ActorSource,
    IncidentStatus,
    MessageRole,
    ScopeType,
    SessionKind,
    SessionStatus,
    TitleSource,
    TitleState,
)
from aiops_its.chat_sessions.persistence import (
    ChatMessageModel,
    ChatSessionModel,
    IncidentCaseModel,
)
from aiops_its.chat_sessions.repository import SessionRepository
from aiops_its.chat_sessions.worker import ChatSessionMaintenanceWorker
from aiops_its.platform_kernel.database import Base


class FakeTitleProvider:
    def __init__(self, title: str = "Tiêu đề điều tra AI"):
        self.title = title

    async def generate(self, first_user: str, first_answer: str) -> str:
        return self.title


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_title_claim_fencing_prevents_stale_completion(session_factory):
    now = datetime(2026, 9, 15, 10, 0, tzinfo=timezone.utc)
    sess_id = str(uuid4())

    async with session_factory() as session:
        sess = ChatSessionModel(
            id=sess_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Hội thoại mới",
            title_state=TitleState.PENDING.value,
            title_available_at=now,
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now,
            updated_at=now,
        )
        session.add(sess)
        await session.commit()

    # 1. Worker A claims pending title with 60s lease
    async with session_factory() as session:
        repo = SessionRepository(session)
        claimed_a = await repo.claim_pending_titles("worker-A", now, lease_seconds=60, limit=1)
        await session.commit()
    assert len(claimed_a) == 1
    token_a = claimed_a[0].claim_token
    assert token_a is not None

    # 2. Worker A's lease expires (now + 70s)
    expired_now = now + timedelta(seconds=70)
    async with session_factory() as session:
        repo = SessionRepository(session)
        recovered = await repo.recover_expired_maintenance_claims(expired_now)
        await session.commit()
    assert recovered == 1

    # 3. Worker B claims the title with new token
    async with session_factory() as session:
        repo = SessionRepository(session)
        claimed_b = await repo.claim_pending_titles("worker-B", expired_now, lease_seconds=60, limit=1)
        await session.commit()
    assert len(claimed_b) == 1
    token_b = claimed_b[0].claim_token
    assert token_b is not None
    assert token_b != token_a

    # 4. Worker B completes title successfully
    async with session_factory() as session:
        repo = SessionRepository(session)
        ok_b = await repo.complete_title(sess_id, token_b, "Tiêu đề từ Worker B", TitleSource.LLM, expired_now)
        await session.commit()
    assert ok_b is True

    # 5. Worker A attempts to complete with stale token A -> must be rejected
    async with session_factory() as session:
        repo = SessionRepository(session)
        ok_a = await repo.complete_title(sess_id, token_a, "Tiêu đề cũ từ Worker A", TitleSource.LLM, expired_now)
        await session.commit()
    assert ok_a is False

    # 6. Verify database retains Worker B's title
    async with session_factory() as session:
        stored = await session.get(ChatSessionModel, sess_id)
        assert stored.title == "Tiêu đề từ Worker B"
        assert stored.title_state == TitleState.READY.value


@pytest.mark.asyncio
async def test_combined_maintenance_pass_closes_archives_and_titles(session_factory):
    now = datetime(2026, 9, 15, 15, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        # 1. Due incident for close
        inc1 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="inc-due-1",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Incident due",
            close_after=now - timedelta(seconds=1),
            opened_at=now - timedelta(hours=1),
            created_at=now - timedelta(hours=1),
            updated_at=now,
        )
        session.add(inc1)
        sess1 = ChatSessionModel(
            id=str(uuid4()),
            incident_id=inc1.id,
            kind=SessionKind.INCIDENT.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.TARGET.value,
            target_id="hotel-reservation",
            title="Incident due",
            created_by_source=ActorSource.SYSTEM.value,
            created_by_actor_id="system",
            created_at=now - timedelta(hours=1),
            updated_at=now,
        )
        session.add(sess1)

        # 2. Still firing incident
        inc2 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="inc-open-2",
            status=IncidentStatus.OPEN.value,
            title="Incident still firing",
            opened_at=now - timedelta(minutes=10),
            created_at=now - timedelta(minutes=10),
            updated_at=now,
        )
        session.add(inc2)

        # 3. Due ad-hoc archive
        sess_archive = ChatSessionModel(
            id=str(uuid4()),
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Adhoc archive due",
            archive_after=now - timedelta(minutes=5),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now - timedelta(days=2),
            updated_at=now,
        )
        session.add(sess_archive)

        # 4. Recent ad-hoc session
        sess_recent = ChatSessionModel(
            id=str(uuid4()),
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Recent adhoc",
            archive_after=now + timedelta(hours=12),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now,
            updated_at=now,
        )
        session.add(sess_recent)

        # 5. Pending title session
        sess_title = ChatSessionModel(
            id=str(uuid4()),
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Pending title session",
            title_state=TitleState.PENDING.value,
            title_available_at=now - timedelta(seconds=10),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now,
            updated_at=now,
        )
        session.add(sess_title)
        session.add(
            ChatMessageModel(
                id=str(uuid4()),
                session_id=sess_title.id,
                role=MessageRole.USER.value,
                actor_source=ActorSource.WEB.value,
                actor_id="web-operator",
                content="Lỗi kết nối PostgreSQL timeout",
                created_at=now,
            )
        )
        await session.commit()

    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=FakeTitleProvider("Điều tra sự cố Database Timeout"),
        now_fn=lambda: now,
    )
    result = await worker.process_once()

    assert result.closed == 1
    assert result.archived == 1
    assert result.titled == 1

    async with session_factory() as session:
        s_inc = await session.get(IncidentCaseModel, inc1.id)
        s_sess1 = await session.get(ChatSessionModel, sess1.id)
        s_arch = await session.get(ChatSessionModel, sess_archive.id)
        s_rec = await session.get(ChatSessionModel, sess_recent.id)
        s_tit = await session.get(ChatSessionModel, sess_title.id)

        assert s_inc.status == IncidentStatus.CLOSED.value
        assert s_sess1.status == SessionStatus.CLOSED.value
        assert s_arch.status == SessionStatus.ARCHIVED.value
        assert s_rec.status == SessionStatus.ACTIVE.value
        assert s_tit.title == "Điều tra sự cố Database Timeout"
        assert s_tit.title_state == TitleState.READY.value
