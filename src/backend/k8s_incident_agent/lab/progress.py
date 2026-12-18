"""Honest, idempotent progress timeline for a lab run.

Every event here is derived from durable :class:`LabRun` fields that are
themselves only ever set once the worker has concrete evidence (a confirmed
baseline observation, a confirmed fault injection, a correlated alert id, an
RCA run id, a recorded recovery observation, ...). Nothing here stamps an
"observed" timestamp for telemetry that was never actually captured, and a
phase this run has not reached yet always stays ``pending`` with ``at=None``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from k8s_incident_agent.lab.domain import ProgressEvent
from k8s_incident_agent.lab.models import LabRun, LabRunState

__all__ = ["build_progress_events", "is_predictive_run"]

_RCA_FAILURE_CODES = {"RCA_FAILED": "failed", "RCA_INSUFFICIENT_DATA": "insufficient_data"}

_PAST_RCA_STATES = {
    LabRunState.RECOVERING,
    LabRunState.VERIFYING_RECOVERY,
    LabRunState.COMPLETED,
    LabRunState.AWAITING_DEMO_RECOVERY,
    LabRunState.AWAITING_MANUAL_RECOVERY,
}

_PAST_RECOVERY_REQUEST_STATES = {
    LabRunState.RECOVERING,
    LabRunState.VERIFYING_RECOVERY,
    LabRunState.COMPLETED,
}


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def is_predictive_run(run: LabRun) -> bool:
    if run.suite_id == "predictive-demo":
        return True
    if run.scenario_id in {"thermal_forecast_prevention", "ups_forecast_prevention"}:
        return True
    if run.expected_alert_names and all("predicted" in name.lower() for name in run.expected_alert_names):
        return True
    if run.prediction_evidence is not None:
        return True
    return False


_is_predictive_run = is_predictive_run


def build_progress_events(run: LabRun) -> tuple[ProgressEvent, ...]:
    """Build the full timeline for ``run`` from its own durable fields."""

    events: list[ProgressEvent] = [
        _baseline_event(run),
        _fault_injected_event(run),
    ]
    if _is_predictive_run(run):
        events.extend([
            _prediction_warming_up_event(run),
            _prediction_observed_event(run),
            _predictive_alert_received_event(run),
            _early_intervention_requested_event(run),
            _actual_limit_crossed_event(run),
        ])
    events.extend([
        _alert_detected_event(run),
        _rca_completed_event(run),
        _recovery_requested_event(run),
        _recovery_verified_event(run),
    ])
    return tuple(events)


def _baseline_event(run: LabRun) -> ProgressEvent:
    observed = run.baseline_observation is not None
    return ProgressEvent(
        key="baseline_verified",
        status="observed" if observed else "pending",
        at=_parse_iso(run.baseline_observation.get("captured_at")) if observed else None,
        explanation="Baseline operational samples were captured before any fault injection.",
        evidence_refs=(),
    )


def _fault_injected_event(run: LabRun) -> ProgressEvent:
    return ProgressEvent(
        key="fault_injected",
        status="observed" if run.fault_injected else "pending",
        at=run.fault_started_at if run.fault_injected else None,
        explanation="The fault-injecting mutation was confirmed by the runtime.",
        evidence_refs=(),
    )


def _alert_detected_event(run: LabRun) -> ProgressEvent:
    observed = run.alert_id is not None
    return ProgressEvent(
        key="alert_detected",
        status="observed" if observed else "pending",
        at=None,
        explanation="A firing alert was correlated to this run's injected fault.",
        evidence_refs=(run.alert_id,) if observed else (),
    )


def _rca_completed_event(run: LabRun) -> ProgressEvent:
    if run.rca_run_id is None:
        return ProgressEvent(
            key="rca_completed",
            status="pending",
            at=None,
            explanation="Root-cause analysis has not yet run for the correlated alert.",
            evidence_refs=(),
        )

    status = "pending"
    if run.state in {LabRunState.FAILED, LabRunState.TIMED_OUT} and run.failure_code in _RCA_FAILURE_CODES:
        status = _RCA_FAILURE_CODES[run.failure_code]
    elif run.state in _PAST_RCA_STATES:
        status = "observed"

    return ProgressEvent(
        key="rca_completed",
        status=status,
        at=None,
        explanation="Root-cause analysis finished for the correlated alert.",
        evidence_refs=(run.rca_run_id,),
    )


def _recovery_requested_event(run: LabRun) -> ProgressEvent:
    observed = run.recovery_requested or run.state in _PAST_RECOVERY_REQUEST_STATES
    return ProgressEvent(
        key="recovery_requested",
        status="observed" if observed else "pending",
        at=run.recovery_started_at if observed else None,
        explanation="Recovery of the injected fault was requested.",
        evidence_refs=(),
    )


def _recovery_verified_event(run: LabRun) -> ProgressEvent:
    observed = run.recovery_status.value == "SUCCEEDED"
    at = None
    if observed and run.recovery_observations:
        at = _parse_iso(run.recovery_observations[-1].get("captured_at"))
    return ProgressEvent(
        key="recovery_verified",
        status="observed" if observed else "pending",
        at=at,
        explanation="Recovery was confirmed by fresh, independently observed samples.",
        evidence_refs=(),
    )


def _prediction_warming_up_event(run: LabRun) -> ProgressEvent:
    observed = run.fault_injected or run.prediction_evidence is not None
    return ProgressEvent(
        key="prediction_warming_up",
        status="observed" if observed else "pending",
        at=run.fault_started_at if observed else None,
        explanation="Thu thập lịch sử quan sát và kiểm tra chất lượng dữ liệu để sẵn sàng dự báo.",
        evidence_refs=(),
    )


def _prediction_observed_event(run: LabRun) -> ProgressEvent:
    evidence = run.prediction_evidence
    has_prediction = (
        evidence is not None
        and (
            evidence.get("data_status") == "READY"
            or evidence.get("central_eta_seconds") is not None
        )
    )
    at = None
    ref_list: list[str] = []
    if has_prediction and evidence:
        at = _parse_iso(evidence.get("evaluated_at"))
        if evidence.get("evidence_ref"):
            ref_list.append(str(evidence["evidence_ref"]))
        elif evidence.get("monitor_id"):
            ref_list.append(str(evidence["monitor_id"]))
    return ProgressEvent(
        key="prediction_observed",
        status="observed" if has_prediction else "pending",
        at=at,
        explanation="Mô hình dự báo đã xác định xu hướng và ước lượng thời gian chạm ngưỡng (ETA).",
        evidence_refs=tuple(ref_list),
    )


def _predictive_alert_received_event(run: LabRun) -> ProgressEvent:
    observed = run.alert_id is not None
    return ProgressEvent(
        key="predictive_alert_received",
        status="observed" if observed else "pending",
        at=None,
        explanation="Hệ thống đã nhận cảnh báo dự báo sớm trước khi xảy ra sự cố thực tế.",
        evidence_refs=(run.alert_id,) if observed else (),
    )


def _early_intervention_requested_event(run: LabRun) -> ProgressEvent:
    observed = (
        run.recovery_requested or run.state in _PAST_RECOVERY_REQUEST_STATES
    ) and run.actual_limit_crossed_at is None
    return ProgressEvent(
        key="early_intervention_requested",
        status="observed" if observed else "pending",
        at=run.recovery_started_at if observed else None,
        explanation="Người vận hành yêu cầu can thiệp sớm để ngăn chặn sự cố trước ngưỡng hỏng.",
        evidence_refs=(),
    )


def _actual_limit_crossed_event(run: LabRun) -> ProgressEvent:
    observed = run.actual_limit_crossed_at is not None
    return ProgressEvent(
        key="actual_limit_crossed",
        status="observed" if observed else "pending",
        at=run.actual_limit_crossed_at if observed else None,
        explanation="Giá trị thực tế chạm hoặc vượt ngưỡng giới hạn vật lý.",
        evidence_refs=(),
    )

