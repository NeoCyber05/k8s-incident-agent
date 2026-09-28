"""Unit tests for SessionRepository and IncidentRepository behaviors."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.chat_sessions import persistence as chat_session_persistence
from aiops_its.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ChatRunState,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
)
from aiops_its.chat_sessions.repository import (
    SessionBusyError,
    SessionClosedError,
    SessionNotFoundError,
    SessionRepository,
)
from aiops_its.platform_kernel.database import Base

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)
WEB_ACTOR = ChatActor(source=ActorSource.WEB, actor_id="web-operator")


@pytest.fixture
async def session_factory():
    assert chat_session_persistence.ChatSessionModel.__tablename__ == "chat_session"
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_fenced_run_claims_and_finish_run(session_factory):
    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)
        await db.commit()

    async with session_factory() as db:
        repo = SessionRepository(db)
        claim = await repo.claim_run(session.id, "web-operator", NOW, lease_seconds=300)
        assert claim.run.state is ChatRunState.RUNNING
        assert claim.run.claim_token

        with pytest.raises(SessionBusyError) as exc_info:
            await repo.claim_run(session.id, "telegram:3001", NOW, lease_seconds=300)
        assert exc_info.value.active_run_id == claim.run.id

        assert await repo.finish_run(
            claim.run.id,
            claim_token="stale-token",
            state=ChatRunState.COMPLETED,
            now=NOW,
        ) is False

        assert await repo.finish_run(
            claim.run.id,
            claim_token=claim.run.claim_token,
            state=ChatRunState.COMPLETED,
            now=NOW,
        ) is True
        await db.commit()


@pytest.mark.asyncio
async def test_claim_run_reclaims_expired_lease(session_factory):
    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)
        first_claim = await repo.claim_run(session.id, "web-operator", NOW, lease_seconds=60)
        await db.commit()

    later = NOW + timedelta(seconds=120)
    async with session_factory() as db:
        repo = SessionRepository(db)
        second_claim = await repo.claim_run(session.id, "web-operator", later, lease_seconds=300)
        assert second_claim.run.id != first_claim.run.id
        assert second_claim.run.state is ChatRunState.RUNNING
        await db.commit()


@pytest.mark.asyncio
async def test_require_writable_validations(session_factory):
    async with session_factory() as db:
        repo = SessionRepository(db)
        with pytest.raises(SessionNotFoundError):
            await repo.require_writable("nonexistent-id", WEB_ACTOR)

        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)
        session_obj = await repo.require_writable(session.id, WEB_ACTOR)
        assert session_obj.id == session.id

        # Other actor cannot write to adhoc
        other_actor = ChatActor(source=ActorSource.TELEGRAM, actor_id="telegram:999")
        with pytest.raises(SessionNotFoundError):
            await repo.require_writable(session.id, other_actor)

        # Closed session raises SessionClosedError
        sess_model = await repo.get(session.id)
        assert sess_model is not None
        # close session
        db_session = await db.get(chat_session_persistence.ChatSessionModel, session.id)
        db_session.status = SessionStatus.CLOSED.value
        await db.flush()

        with pytest.raises(SessionClosedError) as exc_info:
            await repo.require_writable(session.id, WEB_ACTOR)
        assert f"/assistant/{session.id}" in exc_info.value.audit_url


@pytest.mark.asyncio
async def test_require_writable_reactivates_archived_session(session_factory):
    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)
        db_session = await db.get(chat_session_persistence.ChatSessionModel, session.id)
        db_session.status = SessionStatus.ARCHIVED.value
        await db.flush()

        res = await repo.require_writable(session.id, WEB_ACTOR)
        assert res.status is SessionStatus.ACTIVE


@pytest.mark.asyncio
async def test_append_and_list_events(session_factory):
    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)

        ev1 = await repo.append_event(
            session_id=session.id,
            run_id="run-1",
            event_type="status_changed",
            payload={"status": "INVESTIGATING"},
            actor_source=ActorSource.WEB,
            actor_id="web-operator",
            now=NOW,
        )
        assert ev1.sequence == 1

        ev2 = await repo.append_event(
            session_id=session.id,
            run_id="run-1",
            event_type="thought",
            payload={"text": "checking"},
            actor_source=ActorSource.AGENT,
            actor_id="agent",
            now=NOW + timedelta(seconds=1),
        )
        assert ev2.sequence == 2

        all_events = await repo.list_events(session.id, after=0)
        assert len(all_events) == 2
        assert [e.sequence for e in all_events] == [1, 2]

        sub_events = await repo.list_events(session.id, after=1)
        assert len(sub_events) == 1
        assert sub_events[0].sequence == 2


@pytest.mark.asyncio
async def test_add_user_message_and_load_history(session_factory):
    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)

        user_msg = await repo.add_user_message(
            session=session,
            run_id="run-1",
            actor=WEB_ACTOR,
            content="Xin chào hệ thống",
            now=NOW,
        )
        assert user_msg.content == "Xin chào hệ thống"

        # Check events
        events = await repo.list_events(session.id)
        assert len(events) == 1
        assert events[0].event_type == "user_message"
        assert events[0].payload["content"] == "Xin chào hệ thống"

        # Check history
        history = await repo.load_history(session.id)
        assert len(history) == 1
        assert history[0].role == "USER"
        assert history[0].content == "Xin chào hệ thống"


@pytest.mark.asyncio
async def test_channel_binding_crud(session_factory):
    async with session_factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), NOW)

        binding = await repo.add_binding(
            session_id=session.id,
            chat_id="2001",
            message_id="101",
            kind=BindingKind.ALERT_NOTIFICATION,
            notification_thread_id="thread-1",
            now=NOW,
        )
        assert binding.session_id == session.id
        assert binding.external_message_id == "101"

        resolved = await repo.resolve_binding(chat_id="2001", message_id="101")
        assert resolved is not None
        assert resolved.id == binding.id
        assert resolved.session_id == session.id

        unresolved = await repo.resolve_binding(chat_id="2001", message_id="999")
        assert unresolved is None


@pytest.mark.asyncio
async def test_incident_operational_activity_lifecycle(session_factory):
    t0 = datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 9, 23, 10, 5, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 9, 23, 10, 15, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 9, 23, 10, 30, 0, tzinfo=timezone.utc)

    # 1. Open incident at t0
    async with session_factory() as db:
        from aiops_its.alerts.domain import AlertRecord
        from aiops_its.alerts.persistence import AlertRecordModel
        from aiops_its.chat_sessions.domain import IncidentStatus
        from aiops_its.chat_sessions.repository import IncidentRepository

        alert1 = AlertRecord.raise_alert(
            fingerprint="fp-test-1",
            alert_name="HighLatency",
            service="hotel",
            environment="production",
            severity="critical",
            starts_at=t0,
        )
        db.add(AlertRecordModel.from_domain(alert1))
        await db.commit()

        repo = IncidentRepository(db)
        attachment = await repo.attach_alert(
            alert=alert1,
            correlation_key="hotel-corr-1",
            title="Sự cố khách sạn",
            now=t0,
        )
        await db.commit()

        case = await repo.get(attachment.incident.id)
        assert case is not None
        assert case.last_operational_activity_at == t0
        assert case.activity_time_estimated is False
        case_id = case.id

    # 2. Attach new alert at t1 -> advances to t1
    async with session_factory() as db:
        repo = IncidentRepository(db)
        alert2 = AlertRecord.raise_alert(
            fingerprint="fp-test-2",
            alert_name="HighErrors",
            service="hotel",
            environment="production",
            severity="warning",
            starts_at=t1,
        )
        db.add(AlertRecordModel.from_domain(alert2))
        await db.commit()

        await repo.attach_alert(
            alert=alert2,
            correlation_key="hotel-corr-1",
            title="Sự cố khách sạn",
            now=t1,
        )
        await db.commit()

        case = await repo.get(case_id)
        assert case.last_operational_activity_at == t1
        assert case.activity_time_estimated is False

    # 3. Resolve alert1 and alert2 at t2 -> advances to t2 and transitions to RECOVERY_PENDING
    async with session_factory() as db:
        repo = IncidentRepository(db)
        await repo.mark_alert_resolved(alert1.id, now=t2, grace_seconds=600)
        case = await repo.get(case_id)
        assert case.last_operational_activity_at == t2
        assert case.status == IncidentStatus.OPEN

        await repo.mark_alert_resolved(alert2.id, now=t2, grace_seconds=600)
        case = await repo.get(case_id)
        assert case.last_operational_activity_at == t2
        assert case.status == IncidentStatus.RECOVERY_PENDING
        assert case.activity_time_estimated is False
        await db.commit()

    # 4. Claim due closure at t3 -> lease advances updated_at but last_operational_activity_at stays t2
    async with session_factory() as db:
        repo = IncidentRepository(db)
        claimed = await repo.claim_due_incident_closures(worker_id="worker-1", now=t3)
        assert len(claimed) == 1
        assert claimed[0].id == case_id
        await db.commit()

        case = await repo.get(case_id)
        assert case.claim_token is not None
        assert case.claimed_by == "worker-1"
        assert case.last_operational_activity_at == t2
        assert case.activity_time_estimated is False
