from datetime import datetime, timezone

import pytest

from k8s_incident_agent.lab.models import (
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


def test_session_waits_for_target_before_acquiring_lease() -> None:
    run = make_run()
    run.transition_to(LabRunState.WAITING_FOR_TARGET)
    run.transition_to(LabRunState.ACQUIRING_LEASE)
    run.transition_to(LabRunState.VERIFYING_BASELINE)
    run.transition_to(LabRunState.STARTING_EXPERIMENT_WORKLOAD)
    run.transition_to(LabRunState.INJECTING_FAULT)
    assert [item["state"] for item in run.transitions[-5:]] == [
        "WAITING_FOR_TARGET",
        "ACQUIRING_LEASE",
        "VERIFYING_BASELINE",
        "STARTING_EXPERIMENT_WORKLOAD",
        "INJECTING_FAULT",
    ]


def test_ambiguous_fault_attempt_forces_recovery() -> None:
    run = make_run()
    run.state = LabRunState.INJECTING_FAULT
    run.mutation_attempted = True
    terminal = run.fail("RUNTIME_TIMEOUT", timed_out=True)
    assert terminal is LabRunState.TIMED_OUT
    assert run.state is LabRunState.RECOVERING
    assert run.pending_terminal_state is LabRunState.TIMED_OUT
    assert run.recovery_status is RecoveryStatus.PENDING


def test_lab_run_model_roundtrip_includes_session_fields() -> None:
    from k8s_incident_agent.lab.models import LabRunModel

    run = make_run()
    run.mutation_attempted = True
    run.target_generation = "gen-123"
    run.runtime_session_id = "session-456"
    run.lease_name = "k8s-incident-agent-experiment-lock"
    run.mutation_receipt_name = "k8s-incident-agent-session-xyz"

    model = LabRunModel.from_domain(run)
    assert model.mutation_attempted is True
    assert model.target_generation == "gen-123"
    assert model.runtime_session_id == "session-456"
    assert model.lease_name == "k8s-incident-agent-experiment-lock"
    assert model.mutation_receipt_name == "k8s-incident-agent-session-xyz"

    restored = model.to_domain()
    assert restored.mutation_attempted is True
    assert restored.target_generation == "gen-123"
    assert restored.runtime_session_id == "session-456"
    assert restored.lease_name == "k8s-incident-agent-experiment-lock"
    assert restored.mutation_receipt_name == "k8s-incident-agent-session-xyz"

    public_dict = restored.to_public_dict()
    assert public_dict["mutation_attempted"] is True
    assert public_dict["target_generation"] == "gen-123"
    assert public_dict["runtime_session_id"] == "session-456"
    assert public_dict["lease_name"] == "k8s-incident-agent-experiment-lock"
    assert public_dict["mutation_receipt_name"] == "k8s-incident-agent-session-xyz"
