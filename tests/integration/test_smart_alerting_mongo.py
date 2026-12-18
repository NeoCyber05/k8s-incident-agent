"""MongoDB concurrency, lease-fencing, and restart-hydration tests for
Task 7's SmartMonitorRepository.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from k8s_incident_agent.detection.smart.schema import collection_specs as smart_collection_specs
from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema

from k8s_incident_agent.detection.smart.lifecycle import advance_alarm, new_alarm
from k8s_incident_agent.detection.smart.repository import MonitorIdentity, SmartMonitorRepository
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


@pytest.fixture(autouse=True)
async def smart_schema(mongo_db):
    # Claim exclusivity rests on the unique monitor-identity index.
    await ensure_schema(mongo_db, smart_collection_specs())


@pytest.fixture
async def mongo_smart_repository(mongo_db):
    """(repo, key, now, state, result) built from real Task 6 types on MongoDB."""
    repo = SmartMonitorRepository(mongo_db)
    key = _identity()
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
    result = ready_result(60.0, True)
    state = new_alarm(result, "alert")
    return repo, key, now, state, result


@pytest.mark.asyncio
async def test_expired_claim_cannot_commit_new_monitor_state(mongo_smart_repository):
    repo, key, now, state, result = mongo_smart_repository
    claim = await repo.claim(key, "worker-exp", now, lease_seconds=10)
    assert claim is not None
    # Simulate expiration by evaluating with now + 15s (> lease_seconds)
    evaluation_now = now + timedelta(seconds=15)
    decision = await repo.commit_evaluation(claim, state, result, evaluation_now)
    assert decision is None


@pytest.mark.asyncio
async def test_expired_owner_cannot_publish(mongo_smart_repository):
    repo, key, now, state, result = mongo_smart_repository
    first = await repo.claim(key, "a", now, lease_seconds=60)
    assert first is not None
    second = await repo.claim(key, "b", now + timedelta(seconds=61), lease_seconds=60)
    assert second is not None
    assert await repo.commit_evaluation(first, state, result, now + timedelta(seconds=62)) is None


@pytest.mark.asyncio
async def test_concurrent_claims_on_same_identity_only_one_wins(mongo_db):
    key = _identity(monitor_id="concurrent-monitor-mongo")
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)

    async def attempt(worker_id: str):
        repo = SmartMonitorRepository(mongo_db)
        return await repo.claim(key, worker_id, now, lease_seconds=120)

    results = await asyncio.gather(*[attempt(f"worker-{i}") for i in range(10)])
    successes = [r for r in results if r is not None]
    assert len(successes) == 1


@pytest.mark.asyncio
async def test_commit_evaluation_with_fresh_claim_succeeds_and_releases_lease(mongo_db):
    key = _identity(monitor_id="release-monitor-mongo")
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)

    repo = SmartMonitorRepository(mongo_db)
    claim = await repo.claim(key, "worker-a", now, lease_seconds=60)
    assert claim is not None
    result = ready_result(60.0, True)
    state = new_alarm(result, "alert")
    decision = await repo.commit_evaluation(claim, state, result, now)
    assert decision is not None

    # Lease was released on successful commit: a different worker can claim immediately
    repo2 = SmartMonitorRepository(mongo_db)
    reclaim = await repo2.claim(key, "worker-b", now + timedelta(seconds=1), lease_seconds=60)
    assert reclaim is not None
    assert reclaim.state is not None
    assert reclaim.state.anomalous_streak == state.anomalous_streak


@pytest.mark.asyncio
async def test_restart_hydration_state_and_evidence_round_trip(mongo_db):
    """Write state+evidence, re-instantiate repo on same DB,
    confirm state loads correctly and an evidence reference resolves.
    """
    key = _identity(monitor_id="restart-monitor-mongo")
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)

    repo = SmartMonitorRepository(mongo_db)
    claim = await repo.claim(key, "worker-a", now, lease_seconds=60)
    result = ready_result(60.0, True)
    state = new_alarm(result, "alert")
    decision = await repo.commit_evaluation(claim, state, result, now)
    evidence_ref = decision.evidence_ref
    assert evidence_ref is not None

    # Fresh repository instance, same Mongo DB
    fresh_repo = SmartMonitorRepository(mongo_db)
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
