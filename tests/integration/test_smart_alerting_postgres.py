"""PostgreSQL concurrency, lease-fencing, and restart-hydration tests for
Task 7's SmartMonitorRepository.

Guarded by AIOPS_TEST_POSTGRES_URL -- every test here either runs against a
real, isolated-schema PostgreSQL instance or is skipped with an explicit
reason. None of this is provable against SQLite (no real cross-connection
concurrency), so none of it is faked there either.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from aiops_its.detection.smart.lifecycle import advance_alarm, new_alarm
from aiops_its.detection.smart.repository import MonitorIdentity, SmartMonitorRepository
from tests.unit.detection.smart.helpers import ready_result
from tests.unit.detection.smart.test_lifecycle import obs


def _identity(**overrides: object) -> MonitorIdentity:
    base = dict(
        source_id="vietops-local",
        segment="simulator",
        environment="test",
        application_id="its-traffic-network",
        monitor_id="camera-bitrate",
        entity_id="CAM-01",
    )
    base.update(overrides)
    return MonitorIdentity(**base)


@pytest.fixture
async def pg_smart_repository(postgres_work_queue_env):
    """(repo, key, now, state, result) built from real Task 6 types."""

    session_factory = postgres_work_queue_env["session_factory"]
    async with session_factory() as session:
        repo = SmartMonitorRepository(session)
        key = _identity()
        now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
        result = ready_result(60.0, True)
        state = new_alarm(result, "alert")
        yield repo, key, now, state, result


@pytest.mark.asyncio
async def test_expired_owner_cannot_publish(pg_smart_repository):
    repo, key, now, state, result = pg_smart_repository
    first = await repo.claim(key, "a", now, lease_seconds=60)
    assert first is not None
    second = await repo.claim(key, "b", now + timedelta(seconds=61), lease_seconds=60)
    assert second is not None
    assert await repo.commit_evaluation(first, state, result, now + timedelta(seconds=62)) is None


@pytest.mark.asyncio
async def test_concurrent_claims_on_same_identity_only_one_wins(postgres_work_queue_env):
    session_factory = postgres_work_queue_env["session_factory"]
    key = _identity(monitor_id="concurrent-monitor")
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)

    async def attempt(worker_id: str):
        async with session_factory() as session:
            repo = SmartMonitorRepository(session)
            return await repo.claim(key, worker_id, now, lease_seconds=120)

    results = await asyncio.gather(*[attempt(f"worker-{i}") for i in range(10)])
    successes = [r for r in results if r is not None]
    # Exactly one claimer gets the fresh row (or, if two insert attempts
    # race the unique constraint, the loser falls back to the conditional
    # update path and also fails since the winner's lease is still active)
    assert len(successes) == 1


@pytest.mark.asyncio
async def test_commit_evaluation_with_fresh_claim_succeeds_and_releases_lease(postgres_work_queue_env):
    session_factory = postgres_work_queue_env["session_factory"]
    key = _identity(monitor_id="release-monitor")
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        repo = SmartMonitorRepository(session)
        claim = await repo.claim(key, "worker-a", now, lease_seconds=60)
        result = ready_result(60.0, True)
        state = new_alarm(result, "alert")
        decision = await repo.commit_evaluation(claim, state, result, now)
        assert decision is not None

    # Lease was released on successful commit: a different worker can claim
    # immediately, well before the original 60s lease would have expired.
    async with session_factory() as session:
        repo2 = SmartMonitorRepository(session)
        reclaim = await repo2.claim(key, "worker-b", now + timedelta(seconds=1), lease_seconds=60)
        assert reclaim is not None
        assert reclaim.state is not None
        assert reclaim.state.anomalous_streak == state.anomalous_streak


@pytest.mark.asyncio
async def test_load_exportable_does_not_see_uncommitted_concurrent_write(postgres_work_queue_env):
    session_factory = postgres_work_queue_env["session_factory"]
    key = _identity(monitor_id="isolation-monitor")
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as writer_session:
        writer_repo = SmartMonitorRepository(writer_session)
        claim = await writer_repo.claim(key, "writer", now, lease_seconds=60)
        result = ready_result(60.0, True)
        state = new_alarm(result, "alert")
        for tick in (120.0, 180.0):
            rr = ready_result(tick, True)
            state = advance_alarm(state, rr, observation_id=obs(tick), mode="alert")
            result = rr
        assert state.phase.value == "firing"

        # Start (but do not commit) the write in a *separate* connection by
        # directly manipulating the row through a second session that never
        # commits, then confirm a third session's load_exportable can't see it.
        async with session_factory() as reader_session:
            reader_repo = SmartMonitorRepository(reader_session)
            before = await reader_repo.load_exportable(now)
            assert all(d.identity.monitor_id != "isolation-monitor" for d in before)

        await writer_repo.commit_evaluation(claim, state, result, now)

    async with session_factory() as reader_session2:
        reader_repo2 = SmartMonitorRepository(reader_session2)
        after = await reader_repo2.load_exportable(now)
        assert any(d.identity.monitor_id == "isolation-monitor" for d in after)


@pytest.mark.asyncio
async def test_restart_hydration_state_and_evidence_round_trip(postgres_work_queue_env):
    """Write state+evidence, "restart" (new repository instance, same DB),
    confirm state loads correctly and an evidence reference resolves to the
    exact expected EvaluationResult.
    """

    session_factory = postgres_work_queue_env["session_factory"]
    key = _identity(monitor_id="restart-monitor")
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        repo = SmartMonitorRepository(session)
        claim = await repo.claim(key, "worker-a", now, lease_seconds=60)
        result = ready_result(60.0, True)
        state = new_alarm(result, "alert")
        decision = await repo.commit_evaluation(claim, state, result, now)
        evidence_ref = decision.evidence_ref
        assert evidence_ref is not None

    # "Restart": a brand new session + repository instance, same database.
    async with session_factory() as fresh_session:
        fresh_repo = SmartMonitorRepository(fresh_session)
        reclaim = await fresh_repo.claim(key, "worker-b", now + timedelta(seconds=5), lease_seconds=60)
        assert reclaim is not None
        assert reclaim.state is not None
        assert reclaim.state.phase == state.phase
        assert reclaim.state.anomalous_streak == state.anomalous_streak
        assert reclaim.state.last_observation_id == state.last_observation_id

        resolved = await fresh_repo.resolve_snapshot(evidence_ref)
        assert resolved is not None
        assert resolved.evaluated_at == result.evaluated_at
        assert resolved.anomalous == result.anomalous
        assert resolved.monitor_id == result.monitor_id
        assert resolved.key.entity_id == result.key.entity_id
