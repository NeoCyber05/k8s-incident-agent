from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertStatus
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.chat_sessions.domain import (
    ActorSource,
    IncidentStatus,
    MessageRole,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from aiops_its.chat_sessions.persistence import (
    ChatMessageModel,
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
)
from aiops_its.chat_sessions.repository import SessionRepository
from aiops_its.chat_sessions.worker import (
    ChatSessionMaintenanceWorker,
    fallback_title,
)
from aiops_its.platform_kernel.database import Base


class FakeTitleProvider:
    def __init__(self, title: str = "Tóm tắt sự cố", should_fail: bool = False):
        self.title = title
        self.should_fail = should_fail
        self.calls: list[tuple[str, str]] = []

    async def generate(self, first_user: str, first_answer: str) -> str:
        self.calls.append((first_user, first_answer))
        if self.should_fail:
            raise RuntimeError("LLM provider error")
        return self.title


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


def test_fallback_title_logic():
    assert fallback_title("") == "Hội thoại mới"
    assert fallback_title("   ") == "Hội thoại mới"
    assert fallback_title("Kiểm tra hệ thống đặt phòng") == "Kiểm tra hệ thống đặt phòng"
    long_prompt = "A" * 100
    res = fallback_title(long_prompt)
    assert len(res) == 80
    assert res.endswith("…")


@pytest.mark.asyncio
async def test_maintenance_worker_closes_due_incident_and_session(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        # 1. Due incident for closure (resolved, grace period expired)
        inc1 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="corr-1",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố 1 đã hồi phục",
            close_after=now - timedelta(seconds=10),
            opened_at=now - timedelta(minutes=30),
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=10),
        )
        session.add(inc1)
        sess1 = ChatSessionModel(
            id=str(uuid4()),
            incident_id=inc1.id,
            kind=SessionKind.INCIDENT.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.TARGET.value,
            target_id="hotel-reservation",
            title="Sự cố 1 đã hồi phục",
            created_by_source=ActorSource.SYSTEM.value,
            created_by_actor_id="system",
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=10),
        )
        session.add(sess1)

        # 2. Incident not yet due (grace period not expired)
        inc2 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="corr-2",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố 2 đang chờ",
            close_after=now + timedelta(seconds=300),
            opened_at=now - timedelta(minutes=10),
            created_at=now - timedelta(minutes=10),
            updated_at=now,
        )
        session.add(inc2)
        sess2 = ChatSessionModel(
            id=str(uuid4()),
            incident_id=inc2.id,
            kind=SessionKind.INCIDENT.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.TARGET.value,
            target_id="hotel-reservation",
            title="Sự cố 2 đang chờ",
            created_by_source=ActorSource.SYSTEM.value,
            created_by_actor_id="system",
            created_at=now - timedelta(minutes=10),
            updated_at=now,
        )
        session.add(sess2)

        # 3. Due incident but linked alert is FIRING again
        inc3 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="corr-3",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố 3 bắn lại cảnh báo",
            close_after=now - timedelta(seconds=10),
            opened_at=now - timedelta(minutes=20),
            created_at=now - timedelta(minutes=20),
            updated_at=now - timedelta(minutes=10),
        )
        session.add(inc3)
        alert3 = AlertRecordModel(
            id=str(uuid4()),
            fingerprint="fp-3",
            alert_name="CPU Spike",
            service="booking",
            environment="production",
            status=AlertStatus.FIRING.value,
            severity="critical",
            labels={},
            annotations={},
            starts_at=now - timedelta(minutes=20),
            received_at=now - timedelta(minutes=20),
            last_seen_at=now,
            content_hash="hash3",
        )
        session.add(alert3)
        session.add(
            IncidentAlertModel(
                incident_id=inc3.id,
                alert_id=alert3.id,
                fingerprint=alert3.fingerprint,
                alert_version=1,
                correlation_rule="fingerprint",
                attached_at=now - timedelta(minutes=20),
                last_seen_at=now,
            )
        )
        await session.commit()

    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        now_fn=lambda: now,
    )
    result = await worker.process_once()

    assert result.closed == 1

    async with session_factory() as session:
        rechecked_inc1 = await session.get(IncidentCaseModel, inc1.id)
        rechecked_sess1 = await session.get(ChatSessionModel, sess1.id)
        rechecked_inc2 = await session.get(IncidentCaseModel, inc2.id)
        rechecked_inc3 = await session.get(IncidentCaseModel, inc3.id)

        # Incident 1 closed atomically with session 1
        assert rechecked_inc1.status == IncidentStatus.CLOSED.value
        assert rechecked_inc1.closed_at is not None
        assert rechecked_sess1.status == SessionStatus.CLOSED.value

        # Incident 2 remains RECOVERY_PENDING
        assert rechecked_inc2.status == IncidentStatus.RECOVERY_PENDING.value

        # Incident 3 was reopened to OPEN because linked alert is FIRING
        assert rechecked_inc3.status == IncidentStatus.OPEN.value
        assert rechecked_inc3.close_after is None


@pytest.mark.asyncio
async def test_maintenance_worker_archives_due_adhoc_sessions(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        # Ad-hoc session due for archiving
        sess_due = ChatSessionModel(
            id=str(uuid4()),
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Phiên cũ",
            archive_after=now - timedelta(hours=1),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now - timedelta(days=2),
            updated_at=now - timedelta(days=1),
        )
        session.add(sess_due)

        # Ad-hoc session not due
        sess_recent = ChatSessionModel(
            id=str(uuid4()),
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Phiên mới",
            archive_after=now + timedelta(hours=20),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now - timedelta(hours=4),
            updated_at=now - timedelta(hours=4),
        )
        session.add(sess_recent)
        await session.commit()

    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        now_fn=lambda: now,
    )
    result = await worker.process_once()

    assert result.archived == 1

    async with session_factory() as session:
        r_due = await session.get(ChatSessionModel, sess_due.id)
        r_recent = await session.get(ChatSessionModel, sess_recent.id)
        assert r_due.status == SessionStatus.ARCHIVED.value
        assert r_recent.status == SessionStatus.ACTIVE.value


@pytest.mark.asyncio
async def test_maintenance_worker_generates_titles_for_pending_sessions(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    sess_id = str(uuid4())

    async with session_factory() as session:
        sess = ChatSessionModel(
            id=sess_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Hội thoại mới",
            title_state=TitleState.PENDING.value,
            title_available_at=now - timedelta(seconds=5),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now - timedelta(minutes=5),
            updated_at=now - timedelta(minutes=5),
        )
        session.add(sess)
        session.add(
            ChatMessageModel(
                id=str(uuid4()),
                session_id=sess_id,
                role=MessageRole.USER.value,
                actor_source=ActorSource.WEB.value,
                actor_id="web-operator",
                content="Kiểm tra hệ thống Kubernetes cluster",
                created_at=now - timedelta(minutes=5),
            )
        )
        session.add(
            ChatMessageModel(
                id=str(uuid4()),
                session_id=sess_id,
                role=MessageRole.ASSISTANT.value,
                actor_source=ActorSource.AGENT.value,
                actor_id="assistant",
                content="Cluster có 3 node đang hoạt động bình thường.",
                created_at=now - timedelta(minutes=4),
            )
        )
        await session.commit()

    provider = FakeTitleProvider(title="Kiểm tra Kubernetes Cluster")
    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=provider,
        now_fn=lambda: now,
    )
    result = await worker.process_once()

    assert result.titled == 1
    assert len(provider.calls) == 1
    assert provider.calls[0][0] == "Kiểm tra hệ thống Kubernetes cluster"

    async with session_factory() as session:
        updated_sess = await session.get(ChatSessionModel, sess_id)
        assert updated_sess.title == "Kiểm tra Kubernetes Cluster"
        assert updated_sess.title_state == TitleState.READY.value
        assert updated_sess.title_source == TitleSource.LLM.value


@pytest.mark.asyncio
async def test_maintenance_worker_retries_and_falls_back_after_max_attempts(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    sess_id = str(uuid4())

    async with session_factory() as session:
        sess = ChatSessionModel(
            id=sess_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Hội thoại mới",
            title_state=TitleState.PENDING.value,
            title_attempt=0,
            title_available_at=now,
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now,
            updated_at=now,
        )
        session.add(sess)
        session.add(
            ChatMessageModel(
                id=str(uuid4()),
                session_id=sess_id,
                role=MessageRole.USER.value,
                actor_source=ActorSource.WEB.value,
                actor_id="web-operator",
                content="Một câu hỏi dài về CPU usage của service A",
                created_at=now,
            )
        )
        await session.commit()

    provider = FakeTitleProvider(should_fail=True)
    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=provider,
        max_title_attempts=3,
        title_retry_seconds=30,
        now_fn=lambda: now,
    )

    # Pass 1 -> RETRYING (attempt 1)
    await worker.process_once()
    async with session_factory() as session:
        s1 = await session.get(ChatSessionModel, sess_id)
        assert s1.title_state == TitleState.RETRYING.value
        assert s1.title_attempt == 1

    # Pass 2 -> advance time to after title_available_at
    now2 = now + timedelta(seconds=35)
    worker.now_fn = lambda: now2
    await worker.process_once()
    async with session_factory() as session:
        s2 = await session.get(ChatSessionModel, sess_id)
        assert s2.title_state == TitleState.RETRYING.value
        assert s2.title_attempt == 2

    # Pass 3 -> reaches max_attempts (3) -> FAILED + fallback title
    now3 = now2 + timedelta(seconds=35)
    worker.now_fn = lambda: now3
    await worker.process_once()
    async with session_factory() as session:
        s3 = await session.get(ChatSessionModel, sess_id)
        assert s3.title_state == TitleState.FAILED.value
        assert s3.title_attempt == 3
        assert s3.title == "Một câu hỏi dài về CPU usage của service A"
        assert s3.title_source == TitleSource.FALLBACK.value
