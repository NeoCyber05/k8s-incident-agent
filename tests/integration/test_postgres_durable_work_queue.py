from datetime import datetime, timedelta, timezone
import asyncio
import uuid
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel, NotificationState
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.service import NotificationService
from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.work_wake import DurableWorkRepository
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.service import RcaService


@pytest.fixture
async def sqlite_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


async def _create_test_alert(session: AsyncSession, alert_id: str) -> AlertRecord:
    now = datetime.now(timezone.utc)
    alert = AlertRecord.raise_alert(
        fingerprint=f"fp-{alert_id}",
        alert_name="QueueTestAlert",
        service="test-service",
        environment="test",
        severity="critical",
        starts_at=now,
    )
    alert.id = alert_id
    await AlertRepository(session).save(alert)
    return alert


# =========================================================================
# Protocol Compliance Tests
# =========================================================================

@pytest.mark.asyncio
async def test_durable_work_repository_protocol_conformance(sqlite_session_factory):
    async with sqlite_session_factory() as session:
        rca_repo = RcaRepository(session)
        notif_repo = NotificationRepository(session)

        assert isinstance(rca_repo, DurableWorkRepository)
        assert isinstance(notif_repo, DurableWorkRepository)


# =========================================================================
# RCA Queue Tests (SQLite & Logic)
# =========================================================================

@pytest.mark.asyncio
async def test_rca_claim_due_and_lease_renewal(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        await _create_test_alert(session, alert_id)
        run = RcaRun.create(alert_id=alert_id)
        run.available_at = now - timedelta(seconds=10)
        await RcaRepository(session).save_run(run)
        await session.commit()
        run_id = run.id

    # Claim due
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        claimed = await repo.claim_due(
            worker_id="worker-1",
            now=now,
            lease_seconds=300,
            limit=5,
        )
        assert len(claimed) == 1
        item = claimed[0]
        assert item.id == run_id
        assert item.state == RcaState.COLLECTING_CONTEXT
        assert item.claim_token is not None
        assert item.claimed_by == "worker-1"
        assert item.lease_expires_at is not None
        assert item.attempt == 1
        claim_token = item.claim_token

    # Renew lease with correct token
    renew_time = now + timedelta(seconds=50)
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        renewed = await repo.renew_lease(
            work_id=run_id,
            claim_token=claim_token,
            now=renew_time,
            lease_seconds=600,
        )
        assert renewed is True

        updated_run = await repo.get_run_by_id(run_id)
        assert updated_run.lease_expires_at == renew_time + timedelta(seconds=600)

    # Renew lease with wrong token fails
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        renewed = await repo.renew_lease(
            work_id=run_id,
            claim_token="wrong-token",
            now=renew_time,
            lease_seconds=600,
        )
        assert renewed is False


@pytest.mark.asyncio
async def test_rca_stale_token_fenced_out(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        await _create_test_alert(session, alert_id)
        run = RcaRun.create(alert_id=alert_id)
        run.available_at = now - timedelta(seconds=10)
        await RcaRepository(session).save_run(run)
        await session.commit()
        run_id = run.id

    # Worker 1 claims item
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        claimed = await repo.claim_due("worker-1", now, lease_seconds=10, limit=1)
        assert len(claimed) == 1
        token_worker_1 = claimed[0].claim_token

    # Simulate lease expiry and recovery
    future = now + timedelta(seconds=20)
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        recovered = await repo.recover_expired_leases(future)
        assert recovered == 1

    # Worker 2 reclaims item
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        reclaimed = await repo.claim_due("worker-2", future, lease_seconds=300, limit=1)
        assert len(reclaimed) == 1
        token_worker_2 = reclaimed[0].claim_token
        assert token_worker_1 != token_worker_2

    # Worker 1 tries fenced transition to ANALYZING - must fail
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        fenced_ok = await repo.transition_analyzing_fenced(run_id, token_worker_1, future)
        assert fenced_ok is False

        # Worker 1 tries fenced completion - must fail
        complete_ok = await repo.complete_run_fenced(
            run_id=run_id,
            claim_token=token_worker_1,
            state=RcaState.COMPLETED,
            now=future,
        )
        assert complete_ok is False

    # Worker 2 performs fenced transition and completion - succeeds
    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        fenced_ok = await repo.transition_analyzing_fenced(run_id, token_worker_2, future)
        assert fenced_ok is True

        complete_ok = await repo.complete_run_fenced(
            run_id=run_id,
            claim_token=token_worker_2,
            state=RcaState.COMPLETED,
            now=future,
            summary="Root cause analyzed successfully",
        )
        assert complete_ok is True
        await session.commit()

        final_run = await repo.get_run_by_id(run_id)
        assert final_run.state == RcaState.COMPLETED
        assert final_run.claim_token is None
        assert final_run.lease_expires_at is None


@pytest.mark.asyncio
async def test_rca_recover_expired_leases(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id1 = f"alert-1-{uuid.uuid4().hex[:8]}"
    alert_id2 = f"alert-2-{uuid.uuid4().hex[:8]}"
    alert_id3 = f"alert-3-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        await _create_test_alert(session, alert_id1)
        await _create_test_alert(session, alert_id2)
        await _create_test_alert(session, alert_id3)

        # Run 1: Expired lease
        run1 = RcaRun.create(alert_id=alert_id1)
        run1.state = RcaState.COLLECTING_CONTEXT
        run1.claim_token = "token-1"
        run1.lease_expires_at = now - timedelta(seconds=5)
        await RcaRepository(session).save_run(run1)

        # Run 2: Active lease
        run2 = RcaRun.create(alert_id=alert_id2)
        run2.state = RcaState.COLLECTING_CONTEXT
        run2.claim_token = "token-2"
        run2.lease_expires_at = now + timedelta(seconds=120)
        await RcaRepository(session).save_run(run2)

        # Run 3: Completed run (not in flight)
        run3 = RcaRun.create(alert_id=alert_id3)
        run3.state = RcaState.COMPLETED
        run3.lease_expires_at = now - timedelta(seconds=5)
        await RcaRepository(session).save_run(run3)

        await session.commit()
        id1, id2, id3 = run1.id, run2.id, run3.id

    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        recovered_count = await repo.recover_expired_leases(now)
        assert recovered_count == 1

        r1 = await repo.get_run_by_id(id1)
        assert r1.state == RcaState.QUEUED
        assert r1.claim_token is None
        assert r1.lease_expires_at is None

        r2 = await repo.get_run_by_id(id2)
        assert r2.state == RcaState.COLLECTING_CONTEXT
        assert r2.claim_token == "token-2"

        r3 = await repo.get_run_by_id(id3)
        assert r3.state == RcaState.COMPLETED


@pytest.mark.asyncio
async def test_rca_next_due_at(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id1 = f"alert-1-{uuid.uuid4().hex[:8]}"
    alert_id2 = f"alert-2-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        assert await repo.next_due_at() is None

        await _create_test_alert(session, alert_id1)
        await _create_test_alert(session, alert_id2)
        run1 = RcaRun.create(alert_id=alert_id1)
        run1.available_at = now + timedelta(seconds=50)
        await repo.save_run(run1)

        run2 = RcaRun.create(alert_id=alert_id2)
        run2.available_at = now + timedelta(seconds=10)
        await repo.save_run(run2)

        await session.commit()

    async with sqlite_session_factory() as session:
        repo = RcaRepository(session)
        earliest = await repo.next_due_at()
        assert earliest is not None
        assert earliest == run2.available_at


# =========================================================================
# Notification Queue Tests (SQLite & Logic)
# =========================================================================

@pytest.mark.asyncio
async def test_notification_claim_due_and_lease_renewal(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"
    run_id = f"run-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        await _create_test_alert(session, alert_id)
        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
        )
        attempt.available_at = now - timedelta(seconds=5)
        await NotificationRepository(session).save(attempt)
        await session.commit()
        attempt_id = attempt.id

    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        claimed = await repo.claim_due(
            worker_id="notif-worker-1",
            now=now,
            lease_seconds=180,
            limit=10,
        )
        assert len(claimed) == 1
        item = claimed[0]
        assert item.id == attempt_id
        assert item.state == NotificationState.SENDING
        assert item.claimed_by == "notif-worker-1"
        assert item.attempt == 1
        token = item.claim_token

    # Renew lease
    renew_time = now + timedelta(seconds=60)
    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        ok = await repo.renew_lease(attempt_id, token, renew_time, lease_seconds=300)
        assert ok is True

        wrong_ok = await repo.renew_lease(attempt_id, "invalid", renew_time, lease_seconds=300)
        assert wrong_ok is False


@pytest.mark.asyncio
async def test_notification_stale_token_fenced_out(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"
    run_id = f"run-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        await _create_test_alert(session, alert_id)
        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
        )
        attempt.available_at = now - timedelta(seconds=5)
        await NotificationRepository(session).save(attempt)
        await session.commit()
        attempt_id = attempt.id

    # Worker 1 claims
    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        claimed = await repo.claim_due("worker-1", now, lease_seconds=10, limit=1)
        token_1 = claimed[0].claim_token

    # Recover expired lease
    future = now + timedelta(seconds=20)
    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        recovered = await repo.recover_expired_leases(future)
        assert recovered == 1

    # Worker 2 reclaims
    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        reclaimed = await repo.claim_due("worker-2", future, lease_seconds=300, limit=1)
        token_2 = reclaimed[0].claim_token
        assert token_1 != token_2

    # Worker 1 tries fenced completion - must fail
    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        fenced_ok = await repo.complete_attempt_fenced(
            attempt_id=attempt_id,
            claim_token=token_1,
            state=NotificationState.SENT,
            now=future,
            provider_message_id="msg-123",
        )
        assert fenced_ok is False

    # Worker 2 completes with valid token - succeeds
    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        fenced_ok = await repo.complete_attempt_fenced(
            attempt_id=attempt_id,
            claim_token=token_2,
            state=NotificationState.SENT,
            now=future,
            provider_message_id="msg-456",
        )
        assert fenced_ok is True
        await session.commit()

        final_item = await repo.get_by_id(attempt_id)
        assert final_item.state == NotificationState.SENT
        assert final_item.provider_message_id == "msg-456"
        assert final_item.claim_token is None


@pytest.mark.asyncio
async def test_notification_recover_expired_leases(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"
    run_id1 = f"run-1-{uuid.uuid4().hex[:8]}"
    run_id2 = f"run-2-{uuid.uuid4().hex[:8]}"
    run_id3 = f"run-3-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        await _create_test_alert(session, alert_id)

        # Attempt 1: Expired lease
        att1 = NotificationAttempt.create(NotificationChannel.TELEGRAM, alert_id, run_id1)
        att1.state = NotificationState.SENDING
        att1.claim_token = "token-1"
        att1.lease_expires_at = now - timedelta(seconds=10)
        await NotificationRepository(session).save(att1)

        # Attempt 2: Active lease
        att2 = NotificationAttempt.create(NotificationChannel.ONCALL, alert_id, run_id2)
        att2.state = NotificationState.SENDING
        att2.claim_token = "token-2"
        att2.lease_expires_at = now + timedelta(seconds=100)
        await NotificationRepository(session).save(att2)

        # Attempt 3: Already SENT
        att3 = NotificationAttempt.create(NotificationChannel.TELEGRAM, alert_id, run_id3)
        att3.state = NotificationState.SENT
        att3.lease_expires_at = now - timedelta(seconds=10)
        await NotificationRepository(session).save(att3)

        await session.commit()
        id1, id2, id3 = att1.id, att2.id, att3.id

    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        recovered = await repo.recover_expired_leases(now)
        assert recovered == 1

        a1 = await repo.get_by_id(id1)
        assert a1.state == NotificationState.PENDING
        assert a1.claim_token is None
        assert a1.lease_expires_at is None

        a2 = await repo.get_by_id(id2)
        assert a2.state == NotificationState.SENDING
        assert a2.claim_token == "token-2"

        a3 = await repo.get_by_id(id3)
        assert a3 is not None
        assert a3.state == NotificationState.SENT


@pytest.mark.asyncio
async def test_notification_next_due_at(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"
    run_id1 = f"run-1-{uuid.uuid4().hex[:8]}"
    run_id2 = f"run-2-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        assert await repo.next_due_at() is None

        await _create_test_alert(session, alert_id)
        att1 = NotificationAttempt.create(NotificationChannel.TELEGRAM, alert_id, run_id1)
        att1.available_at = now + timedelta(seconds=60)
        await repo.save(att1)

        att2 = NotificationAttempt.create(NotificationChannel.ONCALL, alert_id, run_id2)
        att2.available_at = now + timedelta(seconds=20)
        await repo.save(att2)

        await session.commit()

    async with sqlite_session_factory() as session:
        repo = NotificationRepository(session)
        earliest = await repo.next_due_at()
        assert earliest is not None
        assert earliest == att2.available_at


# =========================================================================
# Service Fencing Integration Tests
# =========================================================================

@pytest.mark.asyncio
async def test_service_fencing_rejects_stale_token(sqlite_session_factory):
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"
    run_id = f"run-{uuid.uuid4().hex[:8]}"

    async with sqlite_session_factory() as session:
        await _create_test_alert(session, alert_id)
        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
        )
        attempt.state = NotificationState.SENDING
        attempt.claim_token = "legitimate-active-token"
        await NotificationRepository(session).save(attempt)
        await session.commit()
        attempt_id = attempt.id

    service = NotificationService(session_factory=sqlite_session_factory)
    # Stale token passed to deliver_attempt
    result = await service.deliver_attempt(attempt_id, claim_token="stale-old-token")
    assert result is None

    async with sqlite_session_factory() as session:
        current = await NotificationRepository(session).get_by_id(attempt_id)
        # Unchanged because stale token was fenced out
        assert current.state == NotificationState.SENDING
        assert current.claim_token == "legitimate-active-token"


# =========================================================================
# PostgreSQL Live Tests (Requires AIOPS_TEST_POSTGRES_URL)
# =========================================================================

@pytest.mark.asyncio
async def test_postgres_concurrent_batch_claim_skip_locked(postgres_work_queue_env):
    """Verify SKIP LOCKED semantics under true concurrent transactions."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime.now(timezone.utc)
    alert_id1 = f"alert-1-{uuid.uuid4().hex[:8]}"
    alert_id2 = f"alert-2-{uuid.uuid4().hex[:8]}"

    # Seed 2 queued runs
    async with session_factory() as session:
        await _create_test_alert(session, alert_id1)
        await _create_test_alert(session, alert_id2)
        run1 = RcaRun.create(alert_id=alert_id1)
        run1.available_at = now - timedelta(seconds=10)
        run2 = RcaRun.create(alert_id=alert_id2)
        run2.available_at = now - timedelta(seconds=5)

        repo = RcaRepository(session)
        await repo.save_run(run1)
        await repo.save_run(run2)
        await session.commit()
        id1, id2 = run1.id, run2.id

    # Worker A and Worker B claim concurrently with limit 1
    async def _worker_claim(worker_name: str):
        async with session_factory() as session:
            repo = RcaRepository(session)
            return await repo.claim_due(
                worker_id=worker_name,
                now=now,
                lease_seconds=300,
                limit=1,
            )

    results_a, results_b = await asyncio.gather(
        _worker_claim("worker-A"),
        _worker_claim("worker-B"),
    )

    claimed_ids = [item.id for item in results_a + results_b]
    assert len(claimed_ids) == 2
    assert set(claimed_ids) == {id1, id2}
    # Distinct items claimed
    assert len(set(claimed_ids)) == 2


@pytest.mark.asyncio
async def test_postgres_stale_token_fenced_out(postgres_work_queue_env):
    """Verify fencing in PostgreSQL when lease expires and another worker claims."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime.now(timezone.utc)
    alert_id = f"alert-{uuid.uuid4().hex[:8]}"
    run_id = f"run-{uuid.uuid4().hex[:8]}"

    async with session_factory() as session:
        await _create_test_alert(session, alert_id)
        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
        )
        attempt.available_at = now - timedelta(seconds=10)
        await NotificationRepository(session).save(attempt)
        await session.commit()
        attempt_id = attempt.id

    # Worker A claims with short lease
    async with session_factory() as session:
        claimed = await NotificationRepository(session).claim_due(
            worker_id="worker-A",
            now=now,
            lease_seconds=5,
            limit=1,
        )
        assert len(claimed) == 1
        stale_token = claimed[0].claim_token

    # Recover expired lease
    future = now + timedelta(seconds=10)
    async with session_factory() as session:
        recovered = await NotificationRepository(session).recover_expired_leases(future)
        assert recovered == 1

    # Worker B claims with new token
    async with session_factory() as session:
        reclaimed = await NotificationRepository(session).claim_due(
            worker_id="worker-B",
            now=future,
            lease_seconds=300,
            limit=1,
        )
        assert len(reclaimed) == 1
        fresh_token = reclaimed[0].claim_token
        assert fresh_token != stale_token

    # Worker A attempts completion with stale token
    async with session_factory() as session:
        fenced_ok = await NotificationRepository(session).complete_attempt_fenced(
            attempt_id=attempt_id,
            claim_token=stale_token,
            state=NotificationState.SENT,
            now=future,
            provider_message_id="old-msg",
        )
        assert fenced_ok is False

    # Worker B completes with fresh token
    async with session_factory() as session:
        fenced_ok = await NotificationRepository(session).complete_attempt_fenced(
            attempt_id=attempt_id,
            claim_token=fresh_token,
            state=NotificationState.SENT,
            now=future,
            provider_message_id="new-msg",
        )
        assert fenced_ok is True
        await session.commit()

        final_item = await NotificationRepository(session).get_by_id(attempt_id)
        assert final_item.state == NotificationState.SENT
        assert final_item.provider_message_id == "new-msg"
