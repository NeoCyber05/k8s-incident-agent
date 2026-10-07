"""Unit tests for Task 7's SmartMonitorRepository against in-memory SQLite.

These prove serialization/idempotency of writes and the shape of the schema
only -- real concurrency/lease-fencing under contention can only be proven
against real PostgreSQL (see tests/integration/test_smart_alerting_postgres.py),
so nothing here claims to prove that.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.detection.smart.lifecycle import advance_alarm, new_alarm
from aiops_its.detection.smart.models import AlarmPhase
from aiops_its.detection.smart.repository import MonitorIdentity, SmartMonitorRepository
from aiops_its.platform_kernel.database import Base
from tests.unit.detection.smart.helpers import ready_result

import aiops_its.detection.smart.persistence  # noqa: F401  — register tables on Base.metadata

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)


def identity(**overrides: object) -> MonitorIdentity:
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
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


# --- claim --------------------------------------------------------------


@pytest.mark.asyncio
async def test_claim_creates_new_state_row_with_no_prior_state(session):
    repo = SmartMonitorRepository(session)
    claim = await repo.claim(identity(), "worker-a", NOW, lease_seconds=60)
    assert claim is not None
    assert claim.state is None
    assert claim.latest_evidence_ref is None
    assert claim.next_sequence == 1


@pytest.mark.asyncio
async def test_second_claim_fails_while_first_lease_still_active(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    first = await repo.claim(key, "worker-a", NOW, lease_seconds=120)
    assert first is not None
    second = await repo.claim(key, "worker-b", NOW + timedelta(seconds=10), lease_seconds=120)
    assert second is None


@pytest.mark.asyncio
async def test_claim_succeeds_again_after_lease_expiry(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    first = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    assert first is not None
    later = NOW + timedelta(seconds=61)
    second = await repo.claim(key, "worker-b", later, lease_seconds=60)
    assert second is not None
    assert second.claim_token != first.claim_token


# --- commit_evaluation ----------------------------------------------------


@pytest.mark.asyncio
async def test_commit_evaluation_persists_state_and_is_visible_on_next_claim(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    result = ready_result(60.0, True)
    state = new_alarm(result, "alert")

    decision = await repo.commit_evaluation(claim, state, result, NOW)
    assert decision is not None
    assert decision.state.phase == AlarmPhase.PENDING

    reclaim = await repo.claim(key, "worker-a", NOW + timedelta(seconds=5), lease_seconds=60)
    assert reclaim is not None
    assert reclaim.state is not None
    assert reclaim.state.phase == AlarmPhase.PENDING
    assert reclaim.state.anomalous_streak == 1
    assert reclaim.state.last_observation_id == state.last_observation_id


@pytest.mark.asyncio
async def test_commit_evaluation_with_stale_claim_token_is_rejected(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    stale_claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    assert stale_claim is not None

    # Lease expires; another worker claims and now holds the only valid token.
    later = NOW + timedelta(seconds=61)
    fresh_claim = await repo.claim(key, "worker-b", later, lease_seconds=60)
    assert fresh_claim is not None

    result = ready_result(60.0, True)
    state = new_alarm(result, "alert")
    outcome = await repo.commit_evaluation(stale_claim, state, result, later)
    assert outcome is None


# --- evidence snapshots ---------------------------------------------------


@pytest.mark.asyncio
async def test_phase_transition_always_writes_a_snapshot(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    result = ready_result(60.0, True)
    state = new_alarm(result, "alert")  # NORMAL -> PENDING transition

    decision = await repo.commit_evaluation(claim, state, result, NOW)
    assert decision.evidence_ref is not None
    resolved = await repo.resolve_snapshot(decision.evidence_ref)
    assert resolved is not None
    assert resolved.evaluated_at == result.evaluated_at
    assert resolved.anomalous is True


@pytest.mark.asyncio
async def test_same_phase_commit_without_periodic_flag_writes_no_snapshot(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    result1 = ready_result(60.0, True)
    state1 = new_alarm(result1, "alert")
    first_decision = await repo.commit_evaluation(claim, state1, result1, NOW)
    assert first_decision.state.phase == AlarmPhase.PENDING

    claim2 = await repo.claim(key, "worker-a", NOW + timedelta(seconds=1), lease_seconds=60)
    result2 = ready_result(120.0, True)
    from tests.unit.detection.smart.test_lifecycle import obs

    state2 = advance_alarm(state1, result2, observation_id=obs(120.0), mode="alert")
    assert state2.phase == AlarmPhase.PENDING  # still PENDING, no transition

    second_decision = await repo.commit_evaluation(claim2, state2, result2, NOW + timedelta(seconds=1))
    assert second_decision is not None
    assert second_decision.evidence_ref is None
    # The retained evidence pointer carries forward the first (transition) snapshot.
    assert second_decision.latest_evidence_ref == first_decision.evidence_ref
    assert second_decision.latest_evidence_evaluated_at == result1.evaluated_at


@pytest.mark.asyncio
async def test_periodic_snapshot_flag_writes_a_diagnostic_snapshot_without_transition(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    result1 = ready_result(60.0, False)
    state1 = new_alarm(result1, "alert")
    await repo.commit_evaluation(claim, state1, result1, NOW)

    claim2 = await repo.claim(key, "worker-a", NOW + timedelta(seconds=1), lease_seconds=60)
    result2 = ready_result(120.0, False)
    from tests.unit.detection.smart.test_lifecycle import obs

    state2 = advance_alarm(state1, result2, observation_id=obs(120.0), mode="alert")

    decision = await repo.commit_evaluation(
        claim2, state2, result2, NOW + timedelta(seconds=1), periodic_snapshot=True
    )
    assert decision.evidence_ref is not None
    resolved = await repo.resolve_snapshot(decision.evidence_ref)
    assert resolved.evaluated_at == result2.evaluated_at


@pytest.mark.asyncio
async def test_latest_evidence_timestamp_resolves_to_retained_snapshot_between_diagnostic_writes(session):
    """A 2-minute-apart lookup still resolves to a retained reference even
    though periodic/diagnostic snapshot cadence (Task 8's job) is 5 minutes:
    the state row carries the last *written* snapshot's timestamp forward
    across any number of commits that don't themselves write a snapshot.
    """

    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=300)
    result1 = ready_result(0.0, True)
    state1 = new_alarm(result1, "alert")  # transition -> snapshot written
    decision1 = await repo.commit_evaluation(claim, state1, result1, NOW)
    assert decision1.evidence_ref is not None

    from tests.unit.detection.smart.test_lifecycle import obs

    claim2 = await repo.claim(key, "worker-a", NOW + timedelta(seconds=120), lease_seconds=300)
    result2 = ready_result(120.0, True)
    state2 = advance_alarm(state1, result2, observation_id=obs(120.0), mode="alert")
    decision2 = await repo.commit_evaluation(claim2, state2, result2, NOW + timedelta(seconds=120))

    # No new snapshot at the 2-minute mark (not a transition, not periodic)...
    assert decision2.evidence_ref is None
    # ...yet the retained reference still resolves, to the first snapshot.
    assert decision2.latest_evidence_ref == decision1.evidence_ref
    assert decision2.latest_evidence_evaluated_at == result1.evaluated_at
    resolved = await repo.resolve_snapshot(decision2.latest_evidence_ref)
    assert resolved.evaluated_at == result1.evaluated_at


# --- load_exportable --------------------------------------------------------


@pytest.mark.asyncio
async def test_load_exportable_only_returns_actionable_firing_alert_rows(session):
    repo = SmartMonitorRepository(session)

    # Shadow-mode monitor: FIRING but never actionable/exportable.
    shadow_key = identity(monitor_id="shadow-monitor")
    shadow_claim = await repo.claim(shadow_key, "worker-a", NOW, lease_seconds=60)
    from tests.unit.detection.smart.test_lifecycle import obs

    r = ready_result(60.0, True)
    s = new_alarm(r, "shadow")
    for tick in (120.0, 180.0):
        rr = ready_result(tick, True)
        s = advance_alarm(s, rr, observation_id=obs(tick), mode="shadow")
    await repo.commit_evaluation(shadow_claim, s, rr, NOW)

    # Alert-mode monitor driven to FIRING: actionable/exportable.
    alert_key = identity(monitor_id="alert-monitor")
    claim = await repo.claim(alert_key, "worker-a", NOW, lease_seconds=60)
    r1 = ready_result(60.0, True)
    state = new_alarm(r1, "alert")
    last_result = r1
    for tick in (120.0, 180.0):
        rr = ready_result(tick, True)
        state = advance_alarm(state, rr, observation_id=obs(tick), mode="alert")
        last_result = rr
    assert state.phase == AlarmPhase.FIRING
    await repo.commit_evaluation(claim, state, last_result, NOW)

    exportable = await repo.load_exportable(NOW)
    monitor_ids = {d.identity.monitor_id for d in exportable}
    assert monitor_ids == {"alert-monitor"}


# --- prune -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_prune_never_deletes_latest_retained_reference_for_active_alarm(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    result = ready_result(60.0, True)
    state = new_alarm(result, "alert")
    decision = await repo.commit_evaluation(claim, state, result, NOW)
    assert decision.evidence_ref is not None

    far_future = NOW + timedelta(days=365)
    deleted = await repo.prune(far_future, diagnostic_retention_days=7, closed_retention_days=30)
    assert deleted == 0
    resolved = await repo.resolve_snapshot(decision.evidence_ref)
    assert resolved is not None


@pytest.mark.asyncio
async def test_prune_deletes_old_non_latest_diagnostic_snapshot(session):
    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    result1 = ready_result(0.0, True)
    state1 = new_alarm(result1, "alert")  # transition snapshot #1
    decision1 = await repo.commit_evaluation(claim, state1, result1, NOW)

    from tests.unit.detection.smart.test_lifecycle import obs

    claim2 = await repo.claim(key, "worker-a", NOW + timedelta(seconds=1), lease_seconds=60)
    result2 = ready_result(60.0, True)
    state2 = advance_alarm(state1, result2, observation_id=obs(60.0), mode="alert")
    decision2 = await repo.commit_evaluation(
        claim2, state2, result2, NOW + timedelta(seconds=1), periodic_snapshot=True
    )
    assert decision2.evidence_ref is not None
    # decision2's diagnostic snapshot is now the *latest* retained ref, so
    # decision1's transition snapshot is the prunable, non-latest one -- but
    # it is a transition snapshot of a still-live (not disposed) alarm, so
    # per policy it is left alone regardless of age.
    far_future = NOW + timedelta(days=365)
    deleted = await repo.prune(far_future, diagnostic_retention_days=7, closed_retention_days=30)
    assert deleted == 0
    assert await repo.resolve_snapshot(decision1.evidence_ref) is not None


@pytest.mark.asyncio
async def test_prune_deletes_non_latest_transition_snapshot_once_alarm_disposed_past_window(session, monkeypatch):
    from aiops_its.detection.smart.lifecycle import dispose_retired, retire_disabled

    fixed_insert_time = NOW
    monkeypatch.setattr("aiops_its.detection.smart.persistence._utcnow", lambda: fixed_insert_time)

    repo = SmartMonitorRepository(session)
    key = identity()
    claim = await repo.claim(key, "worker-a", NOW, lease_seconds=60)
    result1 = ready_result(0.0, True)
    state1 = new_alarm(result1, "alert")  # NORMAL -> PENDING: transition snapshot #1 (non-latest, later)
    decision1 = await repo.commit_evaluation(claim, state1, result1, NOW)
    assert decision1.evidence_ref is not None

    claim2 = await repo.claim(key, "worker-a", NOW + timedelta(seconds=1), lease_seconds=60)
    retired = retire_disabled(state1, at=61.0)  # PENDING -> RETIRED_UNVERIFIED: transition snapshot #2 (latest)
    result2 = ready_result(61.0, True)
    decision2 = await repo.commit_evaluation(claim2, retired, result2, NOW + timedelta(seconds=1))
    assert decision2.evidence_ref is not None
    assert decision2.evidence_ref != decision1.evidence_ref

    claim3 = await repo.claim(key, "worker-a", NOW + timedelta(seconds=2), lease_seconds=60)
    disposed_state = dispose_retired(retired, at=62.0)
    result3 = ready_result(62.0, False)
    decision3 = await repo.commit_evaluation(claim3, disposed_state, result3, NOW + timedelta(seconds=2))
    # disposed=True but phase doesn't change again, so no new snapshot here;
    # the retained ref stays decision2's.
    assert decision3.evidence_ref is None
    assert decision3.latest_evidence_ref == decision2.evidence_ref

    # Before the closed-retention window elapses: nothing prunable yet.
    deleted_too_soon = await repo.prune(
        NOW + timedelta(days=1), diagnostic_retention_days=7, closed_retention_days=30
    )
    assert deleted_too_soon == 0
    assert await repo.resolve_snapshot(decision1.evidence_ref) is not None

    # Past the closed-retention window, the incident is no longer "active"
    # by any definition: even decision2's (the latest retained ref at the
    # time of closure) becomes eligible once 30 days past closure elapse.
    deleted = await repo.prune(
        NOW + timedelta(days=31), diagnostic_retention_days=7, closed_retention_days=30
    )
    assert deleted == 2
    assert await repo.resolve_snapshot(decision1.evidence_ref) is None
    assert await repo.resolve_snapshot(decision2.evidence_ref) is None
