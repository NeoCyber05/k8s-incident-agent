"""MongoDB document mapping and serializers for durable Lab Runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from k8s_incident_agent.lab.models import TERMINAL_STATES, LabRun, LabRunState, RecoveryStatus

LAB_RUNS_COLLECTION = "lab_runs"


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def lab_run_to_document(run: LabRun) -> dict[str, Any]:
    return {
        "_id": run.id,
        "suite_id": run.suite_id,
        "scenario_id": run.scenario_id,
        "problem_id": run.problem_id,
        "telemetry_source": run.telemetry_source,
        "environment": run.environment,
        "execution_mode": run.execution_mode,
        "domain": run.domain,
        "runtime_kind": run.runtime_kind,
        "target_kind": run.target_kind,
        "target_id": run.target_id,
        "application_id": run.application_id,
        "namespace": run.namespace,
        "affected_node_ids": list(run.affected_node_ids),
        "expected_alert_names": list(run.expected_alert_names),
        "scope_key": run.scope_key,
        "idempotency_key": run.idempotency_key,
        "revision": run.revision,
        "hold_for_demo": run.hold_for_demo,
        "demo_hold_seconds": run.demo_hold_seconds,
        "baseline_timeout_seconds": run.baseline_timeout_seconds,
        "alert_timeout_seconds": run.alert_timeout_seconds,
        "recovery_timeout_seconds": run.recovery_timeout_seconds,
        "manual_investigation": run.manual_investigation,
        "manual_hold_seconds": run.manual_hold_seconds,
        "recovery_requested": run.recovery_requested,
        "state": run.state.value if isinstance(run.state, LabRunState) else str(run.state),
        # Drives the partial unique index that allows one active run per scope.
        "active": LabRunState(run.state) not in TERMINAL_STATES,
        "recovery_status": (
            run.recovery_status.value
            if isinstance(run.recovery_status, RecoveryStatus)
            else str(run.recovery_status)
        ),
        "fault_injected": run.fault_injected,
        "mutation_attempted": run.mutation_attempted,
        "pending_terminal_state": (
            run.pending_terminal_state.value
            if isinstance(run.pending_terminal_state, LabRunState)
            else (str(run.pending_terminal_state) if run.pending_terminal_state else None)
        ),
        "runtime_run_id": run.runtime_run_id,
        "runtime_session_id": run.runtime_session_id,
        "lease_name": run.lease_name,
        "mutation_receipt_name": run.mutation_receipt_name,
        "target_generation": run.target_generation,
        "alert_id": run.alert_id,
        "rca_run_id": run.rca_run_id,
        "failure_code": run.failure_code,
        "fault_started_at": _ensure_utc(run.fault_started_at),
        "recovery_started_at": _ensure_utc(run.recovery_started_at),
        "baseline_observation": run.baseline_observation,
        "current_observation": run.current_observation,
        "recovery_observations": list(run.recovery_observations or []),
        "baseline_alert_fingerprints": list(run.baseline_alert_fingerprints or []),
        "linked_alert_ids": list(run.linked_alert_ids or []),
        "progress_events": list(run.progress_events or []),
        "prediction_evidence": run.prediction_evidence,
        "actual_limit_crossed_at": _ensure_utc(run.actual_limit_crossed_at),
        "created_at": _ensure_utc(run.created_at) or datetime.now(timezone.utc),
        "updated_at": _ensure_utc(run.updated_at) or datetime.now(timezone.utc),
        "claimed_at": _ensure_utc(run.claimed_at),
        "transitions": list(run.transitions or []),
    }


def lab_run_from_document(doc: dict[str, Any]) -> LabRun:
    pending_state_val = doc.get("pending_terminal_state")
    pending_state = LabRunState(pending_state_val) if pending_state_val else None

    return LabRun(
        id=doc["_id"],
        suite_id=doc.get("suite_id", ""),
        scenario_id=doc.get("scenario_id", ""),
        problem_id=doc.get("problem_id", ""),
        telemetry_source=doc.get("telemetry_source", ""),
        environment=doc.get("environment", ""),
        execution_mode=doc.get("execution_mode", ""),
        domain=doc.get("domain", "cloud"),
        runtime_kind=doc.get("runtime_kind", "aiopslab"),
        target_kind=doc.get("target_kind"),
        target_id=doc.get("target_id"),
        application_id=doc.get("application_id"),
        namespace=doc.get("namespace"),
        affected_node_ids=list(doc.get("affected_node_ids", [])),
        expected_alert_names=list(doc.get("expected_alert_names", [])),
        scope_key=doc.get("scope_key", ""),
        idempotency_key=doc.get("idempotency_key"),
        revision=doc.get("revision", 1),
        hold_for_demo=bool(doc.get("hold_for_demo", False)),
        demo_hold_seconds=doc.get("demo_hold_seconds", 600),
        baseline_timeout_seconds=doc.get("baseline_timeout_seconds", 300),
        alert_timeout_seconds=doc.get("alert_timeout_seconds", 300),
        recovery_timeout_seconds=doc.get("recovery_timeout_seconds", 300),
        manual_investigation=bool(doc.get("manual_investigation", False)),
        manual_hold_seconds=doc.get("manual_hold_seconds", 3600),
        recovery_requested=bool(doc.get("recovery_requested", False)),
        state=LabRunState(doc["state"]),
        recovery_status=RecoveryStatus(doc.get("recovery_status", "NOT_REQUIRED")),
        fault_injected=bool(doc.get("fault_injected", False)),
        mutation_attempted=bool(doc.get("mutation_attempted", False)),
        pending_terminal_state=pending_state,
        runtime_run_id=doc.get("runtime_run_id"),
        runtime_session_id=doc.get("runtime_session_id"),
        lease_name=doc.get("lease_name"),
        mutation_receipt_name=doc.get("mutation_receipt_name"),
        target_generation=doc.get("target_generation"),
        alert_id=doc.get("alert_id"),
        rca_run_id=doc.get("rca_run_id"),
        failure_code=doc.get("failure_code"),
        fault_started_at=_ensure_utc(doc.get("fault_started_at")),
        recovery_started_at=_ensure_utc(doc.get("recovery_started_at")),
        baseline_observation=doc.get("baseline_observation"),
        current_observation=doc.get("current_observation"),
        recovery_observations=list(doc.get("recovery_observations", [])),
        baseline_alert_fingerprints=list(doc.get("baseline_alert_fingerprints", [])),
        linked_alert_ids=list(doc.get("linked_alert_ids", [])),
        progress_events=list(doc.get("progress_events", [])),
        prediction_evidence=doc.get("prediction_evidence"),
        actual_limit_crossed_at=_ensure_utc(doc.get("actual_limit_crossed_at")),
        created_at=_ensure_utc(doc.get("created_at")) or datetime.now(timezone.utc),
        updated_at=_ensure_utc(doc.get("updated_at")) or datetime.now(timezone.utc),
        claimed_at=_ensure_utc(doc.get("claimed_at")),
        transitions=list(doc.get("transitions", [])),
    )
