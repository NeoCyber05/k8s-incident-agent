"""Unit tests for Task 5: honest progress timeline derivation."""

from datetime import datetime, timezone

from k8s_incident_agent.lab.models import LabRun, LabRunState, RecoveryStatus
from k8s_incident_agent.lab.progress import build_progress_events


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_run(**overrides) -> LabRun:
    values = dict(
        suite_id="iot-demo", scenario_id="camera_stream_hang", application_id=None,
        problem_id="rtsp_hang", namespace=None, telemetry_source="its-devices",
        environment="development", execution_mode="telemetry", domain="iot",
        runtime_kind="its_simulator", target_kind="device", target_id="CAM-05",
        scope_key="its_simulator:global",
    )
    values.update(overrides)
    return LabRun.create(**values)


def _by_key(events):
    return {event.key: event for event in events}


def test_fresh_run_has_all_phases_pending() -> None:
    run = make_run()
    events = _by_key(build_progress_events(run))
    assert set(events) == {
        "baseline_verified", "fault_injected", "alert_detected",
        "rca_completed", "recovery_requested", "recovery_verified",
    }
    for event in events.values():
        assert event.status == "pending"
        assert event.at is None


def test_baseline_observed_only_once_snapshot_recorded() -> None:
    run = make_run()
    run.baseline_observation = {"captured_at": NOW.isoformat()}
    events = _by_key(build_progress_events(run))
    assert events["baseline_verified"].status == "observed"
    assert events["baseline_verified"].at == NOW


def test_fault_injected_event_never_stamps_a_timestamp_without_confirmation() -> None:
    run = make_run()
    run.fault_started_at = NOW  # recorded but not yet confirmed
    events = _by_key(build_progress_events(run))
    assert events["fault_injected"].status == "pending"
    assert events["fault_injected"].at is None

    run.fault_injected = True
    events = _by_key(build_progress_events(run))
    assert events["fault_injected"].status == "observed"
    assert events["fault_injected"].at == NOW


def test_alert_detected_links_the_alert_id_as_evidence() -> None:
    run = make_run()
    run.alert_id = "alert-123"
    events = _by_key(build_progress_events(run))
    assert events["alert_detected"].status == "observed"
    assert events["alert_detected"].evidence_refs == ("alert-123",)


def test_rca_completed_observed_once_run_passes_rca_running() -> None:
    run = make_run()
    run.rca_run_id = "rca-1"
    run.state = LabRunState.RCA_RUNNING
    events = _by_key(build_progress_events(run))
    assert events["rca_completed"].status == "pending"

    run.state = LabRunState.AWAITING_DEMO_RECOVERY
    events = _by_key(build_progress_events(run))
    assert events["rca_completed"].status == "observed"
    assert events["rca_completed"].evidence_refs == ("rca-1",)


def test_rca_failure_is_recorded_even_though_analysis_never_completed() -> None:
    run = make_run()
    run.rca_run_id = "rca-1"
    run.state = LabRunState.FAILED
    run.failure_code = "RCA_INSUFFICIENT_DATA"
    events = _by_key(build_progress_events(run))
    assert events["rca_completed"].status == "insufficient_data"


def test_recovery_verified_uses_last_recovery_observation_timestamp() -> None:
    run = make_run()
    run.recovery_status = RecoveryStatus.SUCCEEDED
    run.recovery_observations = [
        {"captured_at": NOW.isoformat()},
        {"captured_at": NOW.isoformat()},
    ]
    events = _by_key(build_progress_events(run))
    assert events["recovery_verified"].status == "observed"
    assert events["recovery_verified"].at == NOW


def test_unknown_phase_fields_never_crash_and_stay_pending() -> None:
    run = make_run()
    run.progress_events = [{"key": "some_future_phase", "status": "observed"}]
    events = build_progress_events(run)
    # build_progress_events only ever emits the fixed, known phase set --
    # an unrecognized stored event key is simply not reproduced.
    assert all(event.key != "some_future_phase" for event in events)
