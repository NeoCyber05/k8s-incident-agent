from datetime import datetime, timezone

import pytest

from aiops_its.lab.models import (
    InvalidLabRunTransition,
    LabRun,
    LabRunState,
    RecoveryStatus,
)


def make_run() -> LabRun:
    return LabRun.create(
        suite_id="aiopslab",
        scenario_id="hotel-misconfig",
        application_id="hotel-reservation",
        problem_id="misconfig_app_hotel_res-detection-1",
        namespace="test-hotel-reservation",
        telemetry_source="aiopslab-cluster",
        environment="production",
        execution_mode="telemetry",
        now=datetime(2026, 9, 4, tzinfo=timezone.utc),
    )


def test_happy_path_requires_ordered_lifecycle_and_recovery() -> None:
    run = make_run()
    for state in (
        LabRunState.PREPARING_APPLICATION,
        LabRunState.VERIFYING_BASELINE,
        LabRunState.STARTING_WORKLOAD,
        LabRunState.INJECTING_FAULT,
        LabRunState.OBSERVING,
    ):
        run.transition_to(state)
    run.fault_injected = True

    with pytest.raises(InvalidLabRunTransition, match="recovery"):
        run.transition_to(LabRunState.COMPLETED)

    for state in (
        LabRunState.ALERT_DETECTED,
        LabRunState.RCA_RUNNING,
        LabRunState.RECOVERING,
        LabRunState.VERIFYING_RECOVERY,
    ):
        run.transition_to(state)
    run.recovery_status = RecoveryStatus.SUCCEEDED
    run.transition_to(LabRunState.COMPLETED)
    assert run.state is LabRunState.COMPLETED


def test_failure_after_injection_routes_through_recovery() -> None:
    run = make_run()
    run.state = LabRunState.OBSERVING
    run.fault_injected = True

    terminal = run.fail("ALERT_TIMEOUT", timed_out=True)

    assert run.state is LabRunState.RECOVERING
    assert terminal is LabRunState.TIMED_OUT
    assert run.pending_terminal_state is LabRunState.TIMED_OUT


def test_failure_before_injection_is_terminal_without_recovery() -> None:
    run = make_run()
    run.state = LabRunState.VERIFYING_BASELINE

    terminal = run.fail("BASELINE_UNAVAILABLE")

    assert terminal is LabRunState.FAILED
    assert run.state is LabRunState.FAILED
    assert run.recovery_status is RecoveryStatus.NOT_REQUIRED


def test_complete_recovery_is_idempotent_and_applies_pending_terminal() -> None:
    run = make_run()
    run.state = LabRunState.OBSERVING
    run.fault_injected = True
    run.fail("ALERT_TIMEOUT", timed_out=True)

    run.complete_recovery(succeeded=True)
    run.complete_recovery(succeeded=True)

    assert run.state is LabRunState.TIMED_OUT
    assert run.recovery_status is RecoveryStatus.SUCCEEDED
