"""Integration tests for Lab Runs scope uniqueness, recovery CAS, and durable state in MongoDB."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import pytest

from aiops_its.lab.schema import collection_specs as lab_collection_specs
from aiops_its.platform_kernel.mongo_schema import ensure_schema

from aiops_its.lab.domain import ObservationSnapshot, ObservedSample, ProgressEvent
from aiops_its.lab.models import (
    DEFAULT_DEMO_HOLD_SECONDS,
    IOT_GLOBAL_SCOPE_KEY,
    LabRun,
    LabRunState,
    RecoveryStatus,
)
from aiops_its.lab.repository import (
    ActiveLabRunConflictError,
    IdempotencyConflictError,
    LabRunRepository,
)


@pytest.fixture
async def mongo_lab_repo(mongo_db):
    # Idempotency and active-scope guarantees rest on the unique indexes.
    await ensure_schema(mongo_db, lab_collection_specs())
    return LabRunRepository(mongo_db)


@pytest.fixture
async def awaiting_demo_run(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    run = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="hotel-reservation-1",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-reservation",
        namespace="hotel-res",
        now=now,
    )
    # Transition to a state allowing recovery
    run.state = LabRunState.AWAITING_DEMO_RECOVERY
    run.mutation_attempted = True
    run.fault_injected = True
    run.revision = 1
    await mongo_lab_repo.save(run)
    return run


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_recovery_request_wins_over_late_rca_update(mongo_lab_repo, awaiting_demo_run):
    original_revision = awaiting_demo_run.revision
    latest = await mongo_lab_repo.get(awaiting_demo_run.id)
    assert latest is not None
    latest.request_recovery()
    assert await mongo_lab_repo.save_if_revision(latest, original_revision) is True
    assert await mongo_lab_repo.save_if_revision(awaiting_demo_run, original_revision) is False
    stored = await mongo_lab_repo.get(latest.id)
    assert stored is not None
    assert stored.recovery_requested is True


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_concurrent_create_same_idempotency_returns_one_run(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    idempotency_key = "idemp-key-lab-1"

    def make_run():
        return LabRun.create(
            suite_id="aiopslab",
            scenario_id="misconfig_app_hotel_res",
            problem_id="hotel-res-concurrent",
            telemetry_source="aiopslab-hotel",
            environment="staging",
            execution_mode="telemetry",
            application_id="hotel-reservation",
            namespace="hotel-res-concurrent",
            idempotency_key=idempotency_key,
            now=now,
        )

    run1 = make_run()
    run2 = make_run()
    # Concurrent execution
    results = await asyncio.gather(
        mongo_lab_repo.create_or_get(run1),
        mongo_lab_repo.create_or_get(run2),
    )
    assert results[0].id == results[1].id
    assert results[0].idempotency_key == idempotency_key


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_same_idempotency_different_payload_raises_conflict(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    idempotency_key = "idemp-key-lab-2"

    run1 = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-1",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-a",
        idempotency_key=idempotency_key,
        now=now,
    )
    await mongo_lab_repo.create_or_get(run1)

    run2 = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-different",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-a",
        idempotency_key=idempotency_key,
        now=now,
    )
    with pytest.raises(IdempotencyConflictError):
        await mongo_lab_repo.create_or_get(run2)


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_active_runs_same_scope_conflict(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    run1 = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-1",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-shared",
        now=now,
    )
    await mongo_lab_repo.create_or_get(run1)

    run2 = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-2",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-shared",
        now=now,
    )
    with pytest.raises(ActiveLabRunConflictError):
        await mongo_lab_repo.create_or_get(run2)


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_cloud_different_scopes_allowed(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    run1 = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-1",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-ns1",
        now=now,
    )
    run2 = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-2",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-ns2",
        now=now,
    )
    res1 = await mongo_lab_repo.create_or_get(run1)
    res2 = await mongo_lab_repo.create_or_get(run2)
    assert res1.id != res2.id
    active = await mongo_lab_repo.list_active("cloud")
    assert len(active) >= 2


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_iot_global_scope_only_one_active_run(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    run1 = LabRun.create(
        suite_id="iot-demo",
        scenario_id="collector_gap",
        problem_id="iot-prob-1",
        telemetry_source="its-devices",
        environment="demo",
        execution_mode="telemetry",
        domain="iot",
        runtime_kind="its_simulator",
        now=now,
    )
    assert run1.scope_key == IOT_GLOBAL_SCOPE_KEY
    await mongo_lab_repo.create_or_get(run1)

    run2 = LabRun.create(
        suite_id="iot-demo",
        scenario_id="camera_stream_hang",
        problem_id="iot-prob-2",
        telemetry_source="its-devices",
        environment="demo",
        execution_mode="telemetry",
        domain="iot",
        runtime_kind="its_simulator",
        now=now,
    )
    assert run2.scope_key == IOT_GLOBAL_SCOPE_KEY
    with pytest.raises(ActiveLabRunConflictError):
        await mongo_lab_repo.create_or_get(run2)


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_terminal_run_releases_scope(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    run1 = LabRun.create(
        suite_id="iot-demo",
        scenario_id="collector_gap",
        problem_id="iot-prob-terminal-test",
        telemetry_source="its-devices",
        environment="demo",
        execution_mode="telemetry",
        domain="iot",
        runtime_kind="its_simulator",
        now=now,
    )
    await mongo_lab_repo.create_or_get(run1)

    # Transition run1 to terminal
    run1.state = LabRunState.COMPLETED
    await mongo_lab_repo.save(run1)

    # Now run2 with same scope should succeed
    run2 = LabRun.create(
        suite_id="iot-demo",
        scenario_id="collector_gap",
        problem_id="iot-prob-terminal-test",
        telemetry_source="its-devices",
        environment="demo",
        execution_mode="telemetry",
        domain="iot",
        runtime_kind="its_simulator",
        now=now,
    )
    created2 = await mongo_lab_repo.create_or_get(run2)
    assert created2.id == run2.id


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_record_observation_and_progress_events(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    run = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-obs",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-obs",
        now=now,
    )
    run.recovery_started_at = now
    await mongo_lab_repo.create(run)

    snapshot = ObservationSnapshot(
        captured_at=now,
        samples=(
            ObservedSample(
                key="sample-1",
                value=42.0,
                observed_at=now,
                source="its",
                normal=True,
            ),
        ),
        complete=True,
        normal=True,
    )
    events = [
        ProgressEvent(key="step-1", status="observed", explanation="Baseline verified", evidence_refs=("sample-1",)),
    ]
    await mongo_lab_repo.record_observation(run.id, snapshot, events)

    stored = await mongo_lab_repo.get(run.id)
    assert stored is not None
    assert stored.baseline_observation is not None
    assert stored.current_observation is not None
    assert len(stored.recovery_observations) == 1
    assert len(stored.progress_events) == 1
    assert stored.progress_events[0]["key"] == "step-1"


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_claim_next_leases_oldest_active_run(mongo_lab_repo):
    now = datetime.now(timezone.utc)
    run = LabRun.create(
        suite_id="aiopslab",
        scenario_id="misconfig_app_hotel_res",
        problem_id="prob-claim",
        telemetry_source="aiopslab-hotel",
        environment="staging",
        execution_mode="telemetry",
        application_id="hotel-res",
        namespace="hotel-res-claim",
        now=now,
    )
    await mongo_lab_repo.create(run)

    claimed = await mongo_lab_repo.claim_next(lease_seconds=60)
    assert claimed is not None
    assert claimed.id == run.id
    assert claimed.claimed_at is not None

    # Claiming again immediately should return None (already claimed)
    second_claim = await mongo_lab_repo.claim_next(lease_seconds=60)
    assert second_claim is None
