"""Integration tests for incident correlation, attachment lifecycle, pagination, and recovery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.chat_sessions import persistence as chat_session_persistence
from aiops_its.chat_sessions.correlation import CorrelationInput, IncidentCorrelationPolicy
from aiops_its.chat_sessions.domain import (
    ActorSource,
    IncidentStatus,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
)
from aiops_its.chat_sessions.repository import (
    IncidentAttachment,
    IncidentRepository,
    SessionRepository,
)
from aiops_its.platform_kernel.database import Base

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
async def session_factory():
    assert chat_session_persistence.ChatSessionModel.__tablename__ == "chat_session"
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def attach_firing(
    session_factory,
    alert_id: str = "a-1",
    fingerprint: str = "fp-1",
    service: str = "hotel-reservation",
    labels: dict | None = None,
    now: datetime = NOW,
) -> IncidentAttachment:
    all_labels = labels or {"service": service, "alertname": "HighLatency"}
    async with session_factory() as session:
        alert_model = await session.get(AlertRecordModel, alert_id)
        if alert_model is None:
            alert_model = AlertRecordModel(
                id=alert_id,
                fingerprint=fingerprint,
                alert_name="HighLatency",
                service=service,
                environment="production",
                severity="CRITICAL",
                status="FIRING",
                starts_at=now,
                ends_at=None,
                labels=all_labels,
                annotations={"summary": "High latency observed"},
                received_at=now,
                last_seen_at=now,
                content_hash=f"hash-{alert_id}",
                version=1,
            )
            session.add(alert_model)
            await session.flush()

        alert = alert_model.to_domain()
        policy = IncidentCorrelationPolicy()
        key = policy.key_for(
            CorrelationInput(fingerprint=fingerprint, target_id=service, labels=all_labels)
        )
        repo = IncidentRepository(session)
        attachment = await repo.attach_alert(
            alert=alert, correlation_key=key, title=f"{service} · HighLatency", now=now
        )
        await session.commit()
        return attachment


async def close_incident(session_factory, incident_id: str, now: datetime = NOW):
    async with session_factory() as session:
        inc = await session.get(chat_session_persistence.IncidentCaseModel, incident_id)
        assert inc is not None
        inc.status = IncidentStatus.CLOSED.value
        inc.closed_at = now

        sess = await session.scalar(
            select(chat_session_persistence.ChatSessionModel).where(
                chat_session_persistence.ChatSessionModel.incident_id == incident_id
            )
        )
        if sess is not None:
            sess.status = SessionStatus.CLOSED.value
            sess.closed_at = now
        await session.commit()


@pytest.mark.asyncio
async def test_attach_same_correlation_key_reuses_open_incident(session_factory):
    first = await attach_firing(session_factory, alert_id="a-1", fingerprint="fp-1")
    second = await attach_firing(session_factory, alert_id="a-1", fingerprint="fp-1")
    assert second.incident.id == first.incident.id
    assert second.session.id == first.session.id
    assert first.created is True
    assert second.created is False


@pytest.mark.asyncio
async def test_closed_occurrence_creates_new_incident_for_same_alert(session_factory):
    first = await attach_firing(session_factory, alert_id="a-1", fingerprint="fp-1")
    await close_incident(session_factory, first.incident.id)
    second = await attach_firing(session_factory, alert_id="a-1", fingerprint="fp-1")
    assert second.incident.id != first.incident.id
    assert second.session.id != first.session.id
    assert second.created is True


@pytest.mark.asyncio
async def test_recovery_and_reopen_lifecycle(session_factory):
    attachment = await attach_firing(session_factory, alert_id="a-1", fingerprint="fp-1")
    inc_id = attachment.incident.id

    # Mark resolved -> triggers recovery pending with 600s grace
    async with session_factory() as session:
        repo = IncidentRepository(session)
        updated = await repo.mark_alert_resolved("a-1", now=NOW, grace_seconds=600)
        assert updated is not None
        assert updated.status is IncidentStatus.RECOVERY_PENDING
        assert updated.close_after == NOW + timedelta(seconds=600)
        await session.commit()

    # Reopen for alert cancels recovery
    async with session_factory() as session:
        repo = IncidentRepository(session)
        reopened = await repo.reopen_for_alert("a-1", now=NOW + timedelta(seconds=120))
        assert reopened is not None
        assert reopened.status is IncidentStatus.OPEN
        assert reopened.close_after is None
        await session.commit()


@pytest.mark.asyncio
async def test_pagination_and_actor_visibility(session_factory):
    # Create an incident session
    attachment = await attach_firing(session_factory, alert_id="a-1", fingerprint="fp-1")

    # Create 2 adhoc sessions for web-operator
    async with session_factory() as session:
        repo = SessionRepository(session)
        web_s1 = await repo.create_adhoc(
            "web-operator",
            SessionScope(type=ScopeType.SYSTEM),
            NOW + timedelta(seconds=10),
            source=ActorSource.WEB,
        )
        web_s2 = await repo.create_adhoc(
            "web-operator",
            SessionScope(type=ScopeType.SYSTEM),
            NOW + timedelta(seconds=20),
            source=ActorSource.WEB,
        )
        # Create 1 adhoc session for telegram:3001
        tele_s1 = await repo.create_adhoc(
            "telegram:3001",
            SessionScope(type=ScopeType.SYSTEM),
            NOW + timedelta(seconds=30),
            source=ActorSource.TELEGRAM,
        )
        await session.commit()

    # web-operator sees incident sessions + its own ad-hoc sessions, but NOT telegram:3001 ad-hoc
    async with session_factory() as session:
        repo = SessionRepository(session)
        items, cursor = await repo.list_visible(
            actor_id="web-operator",
            kind=None,
            status=None,
            limit=10,
        )
        visible_ids = {s.id for s in items}
        assert attachment.session.id in visible_ids
        assert web_s1.id in visible_ids
        assert web_s2.id in visible_ids
        assert tele_s1.id not in visible_ids

        # Test pagination order (last_activity_at DESC, id DESC)
        page1, next_cur = await repo.list_visible(
            actor_id="web-operator",
            kind=None,
            status=None,
            limit=2,
        )
        assert len(page1) == 2
        assert next_cur is not None

        page2, _ = await repo.list_visible(
            actor_id="web-operator",
            kind=None,
            status=None,
            limit=2,
            cursor=next_cur,
        )
        assert len(page2) == 1
        assert page1[0].id != page2[0].id
