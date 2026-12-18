"""Unit tests for Task 2: durable demo-hold run fields and state transitions."""

from datetime import datetime, timezone

import pytest

from k8s_incident_agent.lab.domain import ObservationSnapshot, ObservedSample, ProgressEvent
from k8s_incident_agent.lab.models import (
    InvalidLabRunTransition,
    LabRun,
    LabRunModel,
    LabRunState,
    RecoveryStatus,
)
from k8s_incident_agent.lab.repository import (
    ActiveLabRunConflictError,
    IdempotencyConflictError,
    LabRunRepository,
)


def make_cloud_run(**overrides) -> LabRun:
    values = dict(
        suite_id="aiopslab",
        scenario_id="hotel-misconfig",
        application_id="hotel-reservation",
        problem_id="misconfig_app_hotel_res-detection-1",
        namespace="test-hotel-reservation",
        telemetry_source="aiopslab-cluster",
        environment="production",
        execution_mode="telemetry",
    )
    values.update(overrides)
    return LabRun.create(**values)


def test_iot_does_not_require_fake_kubernetes_namespace() -> None:
    run = LabRun.create(
        suite_id="iot-demo", scenario_id="camera_stream_hang",
        application_id=None, problem_id="rtsp_hang", namespace=None,
        telemetry_source="its-devices", environment="development", execution_mode="telemetry",
        domain="iot", runtime_kind="its_simulator", target_kind="device", target_id="CAM-05",
        scope_key="its_simulator:global", hold_for_demo=True,
    )
    assert run.namespace is None
    assert run.manual_investigation is False


def test_iot_run_model_roundtrip_with_null_cloud_fields() -> None:
    run = LabRun.create(
        suite_id="iot-demo", scenario_id="camera_stream_hang",
        application_id=None, problem_id="rtsp_hang", namespace=None,
        telemetry_source="its-devices", environment="development", execution_mode="telemetry",
        domain="iot", runtime_kind="its_simulator", target_kind="device", target_id="CAM-05",
        scope_key="its_simulator:global", hold_for_demo=True,
    )
    model = LabRunModel.from_domain(run)
    assert model.application_id is None
    assert model.namespace is None
    assert model.domain == "iot"
    assert model.scope_key == "its_simulator:global"

    restored = model.to_domain()
    assert restored.application_id is None
    assert restored.namespace is None
    assert restored.domain == "iot"
    assert restored.target_kind == "device"
    assert restored.target_id == "CAM-05"
    assert restored.hold_for_demo is True
    assert restored.demo_hold_seconds == 600
    assert restored.revision == 1


def test_cloud_run_defaults_scope_key_from_legacy_fields() -> None:
    run = make_cloud_run()
    assert run.domain == "cloud"
    assert run.runtime_kind == "aiopslab"
    assert run.scope_key == "aiopslab-cluster:hotel-reservation:test-hotel-reservation"
    assert run.revision == 1
    assert run.hold_for_demo is False
    assert run.demo_hold_seconds == 600


def test_cloud_run_requires_application_and_namespace() -> None:
    with pytest.raises(ValueError):
        make_cloud_run(application_id=None)
    with pytest.raises(ValueError):
        make_cloud_run(namespace=None)


def test_demo_hold_seconds_must_be_within_accepted_range() -> None:
    with pytest.raises(ValueError):
        make_cloud_run(demo_hold_seconds=10)
    with pytest.raises(ValueError):
        make_cloud_run(demo_hold_seconds=5000)


def test_rca_terminal_transitions_to_awaiting_demo_recovery_when_hold_requested() -> None:
    run = make_cloud_run(hold_for_demo=True)
    run.state = LabRunState.RCA_RUNNING
    run.fault_injected = True
    run.transition_to(LabRunState.AWAITING_DEMO_RECOVERY)
    assert run.state is LabRunState.AWAITING_DEMO_RECOVERY

    run.request_recovery()
    assert run.recovery_requested is True
    run.transition_to(LabRunState.RECOVERING)
    assert run.state is LabRunState.RECOVERING


@pytest.mark.parametrize(
    "state",
    [
        LabRunState.OBSERVING,
        LabRunState.ALERT_DETECTED,
        LabRunState.RCA_RUNNING,
        LabRunState.AWAITING_MANUAL_RECOVERY,
        LabRunState.AWAITING_DEMO_RECOVERY,
    ],
)
def test_recovery_request_permitted_after_mutation_in_held_states(state: LabRunState) -> None:
    run = make_cloud_run()
    run.state = state
    run.fault_injected = True
    run.request_recovery()
    assert run.recovery_requested is True


def test_recovery_request_rejected_before_mutation() -> None:
    run = make_cloud_run()
    run.state = LabRunState.VERIFYING_BASELINE
    with pytest.raises(InvalidLabRunTransition):
        run.request_recovery()


def test_recovery_request_wins_over_later_rca_completion() -> None:
    run = make_cloud_run(hold_for_demo=True)
    run.state = LabRunState.RCA_RUNNING
    run.fault_injected = True
    run.request_recovery()

    with pytest.raises(InvalidLabRunTransition):
        run.transition_to(LabRunState.AWAITING_DEMO_RECOVERY)

    run.transition_to(LabRunState.RECOVERING)
    assert run.state is LabRunState.RECOVERING


def test_cancel_records_recovery_intent_without_bypassing_cleanup() -> None:
    run = make_cloud_run()
    run.state = LabRunState.OBSERVING
    run.fault_injected = True

    terminal = run.fail("CANCELLED_BY_USER", cancelled=True)

    assert terminal is LabRunState.CANCELLED
    assert run.state is LabRunState.RECOVERING
    assert run.pending_terminal_state is LabRunState.CANCELLED


def test_cancel_preserves_original_rca_failure_outcome_after_cleanup() -> None:
    run = make_cloud_run()
    run.state = LabRunState.RCA_RUNNING
    run.fault_injected = True

    first_terminal = run.fail("RCA_FAILED")
    assert first_terminal is LabRunState.FAILED
    assert run.state is LabRunState.RECOVERING

    second_terminal = run.fail("CANCELLED_BY_USER", cancelled=True)

    # The original RCA failure outcome wins; cancellation must not overwrite it.
    assert second_terminal is LabRunState.FAILED
    assert run.pending_terminal_state is LabRunState.FAILED
    assert run.failure_code == "RCA_FAILED"
    assert run.state is LabRunState.RECOVERING

    run.complete_recovery(succeeded=True)
    assert run.state is LabRunState.FAILED


def test_expected_alert_names_snapshot_is_stored_on_the_run() -> None:
    run = make_cloud_run(expected_alert_names=["high_error_ratio", "latency_spike"])
    assert list(run.expected_alert_names) == ["high_error_ratio", "latency_spike"]


def make_iot_run(**overrides) -> LabRun:
    values = dict(
        suite_id="iot-demo", scenario_id="camera_stream_hang",
        application_id=None, problem_id="rtsp_hang", namespace=None,
        telemetry_source="its-devices", environment="development", execution_mode="telemetry",
        domain="iot", runtime_kind="its_simulator", target_kind="device", target_id="CAM-05",
    )
    values.update(overrides)
    return LabRun.create(**values)


@pytest.fixture
async def session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory


@pytest.mark.asyncio
async def test_create_or_get_iot_round_trip_with_null_cloud_fields(session_factory) -> None:
    run = make_iot_run(idempotency_key="idem-iot-1")
    async with session_factory() as session:
        created = await LabRunRepository(session).create_or_get(run)
    assert created.application_id is None
    assert created.namespace is None

    async with session_factory() as session:
        fetched = await LabRunRepository(session).get(created.id)
    assert fetched is not None
    assert fetched.application_id is None
    assert fetched.namespace is None
    assert fetched.domain == "iot"


@pytest.mark.asyncio
async def test_create_or_get_legacy_cloud_backfill_round_trip(session_factory) -> None:
    run = make_cloud_run(idempotency_key="idem-cloud-1")
    async with session_factory() as session:
        created = await LabRunRepository(session).create_or_get(run)
    assert created.scope_key == "aiopslab-cluster:hotel-reservation:test-hotel-reservation"

    async with session_factory() as session:
        fetched = await LabRunRepository(session).get(created.id)
    assert fetched is not None
    assert fetched.application_id == "hotel-reservation"
    assert fetched.namespace == "test-hotel-reservation"


@pytest.mark.asyncio
async def test_create_or_get_concurrent_same_key_requests_converge(session_factory) -> None:
    run_a = make_iot_run(idempotency_key="idem-shared")
    run_b = make_iot_run(idempotency_key="idem-shared")

    async with session_factory() as session_one, session_factory() as session_two:
        first = await LabRunRepository(session_one).create_or_get(run_a)
        second = await LabRunRepository(session_two).create_or_get(run_b)

    assert first.id == second.id


@pytest.mark.asyncio
async def test_create_or_get_same_key_different_payload_conflicts(session_factory) -> None:
    run_a = make_iot_run(idempotency_key="idem-mismatch", scenario_id="camera_stream_hang")
    run_b = make_iot_run(idempotency_key="idem-mismatch", scenario_id="camera_offline")

    async with session_factory() as session:
        await LabRunRepository(session).create_or_get(run_a)

    async with session_factory() as session:
        with pytest.raises(IdempotencyConflictError):
            await LabRunRepository(session).create_or_get(run_b)


@pytest.mark.asyncio
async def test_create_or_get_different_requests_on_active_simulator_conflict(session_factory) -> None:
    run_a = make_iot_run()
    run_b = make_iot_run(scenario_id="camera_offline")

    async with session_factory() as session:
        await LabRunRepository(session).create_or_get(run_a)

    async with session_factory() as session:
        with pytest.raises(ActiveLabRunConflictError):
            await LabRunRepository(session).create_or_get(run_b)


@pytest.mark.asyncio
async def test_save_if_revision_compare_and_swap(session_factory) -> None:
    run = make_cloud_run()
    async with session_factory() as session:
        repository = LabRunRepository(session)
        await repository.create_or_get(run)

    async with session_factory() as session:
        repository = LabRunRepository(session)
        fetched = await repository.get(run.id)
        assert fetched.revision == 1
        ok = await repository.save_if_revision(fetched, expected_revision=1)
        assert ok is True
        assert fetched.revision == 2

    async with session_factory() as session:
        repository = LabRunRepository(session)
        fetched_again = await repository.get(run.id)
        assert fetched_again.revision == 2


@pytest.mark.asyncio
async def test_save_if_revision_rejects_stale_worker_without_overwriting(session_factory) -> None:
    run = make_cloud_run()
    async with session_factory() as session:
        repository = LabRunRepository(session)
        await repository.create_or_get(run)

    async with session_factory() as session:
        repository = LabRunRepository(session)
        stale_copy = await repository.get(run.id)
        fresh_copy = await repository.get(run.id)

        ok_first = await repository.save_if_revision(fresh_copy, expected_revision=1)
        assert ok_first is True

        # stale_copy still thinks the revision is 1 -- it must lose, and must not
        # overwrite the newer recovery intent already persisted by fresh_copy.
        stale_copy.recovery_requested = True
        ok_second = await repository.save_if_revision(stale_copy, expected_revision=1)
        assert ok_second is False

    async with session_factory() as session:
        repository = LabRunRepository(session)
        final = await repository.get(run.id)
        assert final.revision == 2


@pytest.mark.asyncio
async def test_record_observation_persists_new_json_objects_not_in_place_mutation(session_factory) -> None:
    run = make_cloud_run()
    async with session_factory() as session:
        repository = LabRunRepository(session)
        await repository.create_or_get(run)

    first_snapshot = ObservationSnapshot(
        captured_at=datetime(2026, 10, 11, 0, 0, 0, tzinfo=timezone.utc),
        samples=(ObservedSample(key="latency_ms", value=12.0, source="prometheus"),),
        complete=True,
        normal=True,
    )
    first_events = [
        ProgressEvent(key="baseline", status="observed", explanation="baseline captured", evidence_refs=())
    ]

    async with session_factory() as session:
        await LabRunRepository(session).record_observation(run.id, first_snapshot, first_events)

    async with session_factory() as session:
        fetched = await LabRunRepository(session).get(run.id)
    assert fetched.baseline_observation is not None
    assert fetched.current_observation == fetched.baseline_observation
    assert [event["key"] for event in fetched.progress_events] == ["baseline"]

    second_snapshot = ObservationSnapshot(
        captured_at=datetime(2026, 10, 11, 0, 5, 0, tzinfo=timezone.utc),
        samples=(ObservedSample(key="latency_ms", value=999.0, source="prometheus"),),
        complete=True,
        normal=False,
    )
    second_events = [
        ProgressEvent(key="alert", status="observed", explanation="alert fired", evidence_refs=())
    ]

    async with session_factory() as session:
        await LabRunRepository(session).record_observation(run.id, second_snapshot, second_events)

    async with session_factory() as session:
        fetched_again = await LabRunRepository(session).get(run.id)

    # baseline_observation must remain the first captured snapshot; current_observation
    # must advance. Both are brand new JSON objects, not a mutated shared reference.
    assert fetched_again.baseline_observation != fetched_again.current_observation
    assert fetched_again.current_observation["samples"][0]["value"] == 999.0
    assert {event["key"] for event in fetched_again.progress_events} == {"baseline", "alert"}
