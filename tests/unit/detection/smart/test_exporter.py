"""Unit tests for Task 8's SmartDecisionCollector Prometheus exporter."""

from __future__ import annotations

from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families

from k8s_incident_agent.detection.smart.exporter import SmartAlarmView, SmartDecisionCollector, build_registry
from k8s_incident_agent.detection.smart.lifecycle import new_alarm
from k8s_incident_agent.detection.smart.models import AlarmPhase
from k8s_incident_agent.detection.smart.repository import MonitorIdentity
from tests.unit.detection.smart.helpers import ready_result


def _identity(**overrides: object) -> MonitorIdentity:
    base = dict(
        source_id="vietops-local",
        segment="simulator",
        environment="pilot",
        application_id="its-traffic-network",
        monitor_id="camera-bitrate",
        entity_id="CAM-01",
    )
    base.update(overrides)
    return MonitorIdentity(**base)


def _view(identity: MonitorIdentity, *, anomalous: bool = False, mode: str = "alert", **result_overrides) -> SmartAlarmView:
    result = ready_result(1000.0, anomalous)
    if result_overrides:
        from dataclasses import replace

        result = replace(result, **result_overrides)
    state = new_alarm(result, mode)
    return SmartAlarmView(
        identity=identity,
        state=state,
        result=result,
        site="pilot-site",
        scope_type="camera",
        service="its-traffic-network",
        signal_family="video",
        owns_action=(mode == "alert"),
    )


def _parse(text: str) -> dict:
    families = {}
    for family in text_string_to_metric_families(text):
        families[family.name] = family
    return families


def test_collect_output_is_parseable_prometheus_text() -> None:
    collector = SmartDecisionCollector()
    collector.update([_view(_identity())])
    collector.set_ready(True)
    collector.set_last_tick_completed(1234.0)

    registry = build_registry(collector)
    text = generate_latest(registry).decode("utf-8")
    families = _parse(text)

    assert "smart_monitor_alarm_active" in families
    assert "smart_alert_worker_ready" in families
    assert "smart_alert_worker_last_tick_completed_timestamp_seconds" in families


def test_alarm_active_only_true_for_actionable_firing() -> None:
    collector = SmartDecisionCollector()
    identity = _identity()

    # A freshly-created alarm starts NORMAL -> never actionable.
    collector.update([_view(identity, anomalous=False, mode="alert")])
    text = generate_latest(build_registry(collector)).decode("utf-8")
    families = _parse(text)
    samples = families["smart_monitor_alarm_active"].samples
    assert samples[0].value == 0.0


def test_shadow_mode_never_actionable_even_when_firing() -> None:
    collector = SmartDecisionCollector()
    identity = _identity()
    view = _view(identity, anomalous=True, mode="shadow")
    collector.update([view])

    text = generate_latest(build_registry(collector)).decode("utf-8")
    families = _parse(text)
    alarm_samples = families["smart_monitor_alarm_active"].samples
    assert all(sample.value == 0.0 for sample in alarm_samples)

    # Shadow monitors must never claim thermal/action ownership.
    owns_family = families.get("smart_monitor_owns_thermal_action")
    assert owns_family is None or len(owns_family.samples) == 0


def test_owns_thermal_action_only_for_alert_mode() -> None:
    collector = SmartDecisionCollector()
    identity = _identity()
    collector.update([_view(identity, mode="alert")])

    text = generate_latest(build_registry(collector)).decode("utf-8")
    families = _parse(text)
    owns_family = families["smart_monitor_owns_thermal_action"]
    assert len(owns_family.samples) == 1
    assert owns_family.samples[0].value == 1.0


def test_retired_metric_distinct_from_normal_and_firing() -> None:
    collector = SmartDecisionCollector()
    identity = _identity()
    result = ready_result(1000.0, True)
    state = new_alarm(result, "alert")
    from dataclasses import replace

    retired_state = replace(state, phase=AlarmPhase.RETIRED_UNVERIFIED)
    view = SmartAlarmView(identity=identity, state=retired_state, result=result)
    collector.update([view])

    text = generate_latest(build_registry(collector)).decode("utf-8")
    families = _parse(text)
    assert families["smart_monitor_retired"].samples[0].value == 1.0
    assert families["smart_monitor_alarm_active"].samples[0].value == 0.0


def test_absent_bound_is_omitted_not_zero() -> None:
    collector = SmartDecisionCollector()
    identity = _identity()
    # ready_result's fixture details is {} -- no baseline/lower/upper at all.
    collector.update([_view(identity)])

    text = generate_latest(build_registry(collector)).decode("utf-8")
    families = _parse(text)
    lower_family = families.get("smart_monitor_lower_bound")
    assert lower_family is None or len(lower_family.samples) == 0


def test_valid_numeric_detail_is_exported() -> None:
    collector = SmartDecisionCollector()
    identity = _identity()
    collector.update([_view(identity, details={"baseline": 42.0, "lower": 10.0, "upper": 90.0, "score": 1.5})])

    text = generate_latest(build_registry(collector)).decode("utf-8")
    families = _parse(text)
    assert families["smart_monitor_baseline_value"].samples[0].value == 42.0
    assert families["smart_monitor_lower_bound"].samples[0].value == 10.0
    assert families["smart_monitor_upper_bound"].samples[0].value == 90.0
    assert families["smart_monitor_score"].samples[0].value == 1.5


def test_simulator_and_real_segment_do_not_collide() -> None:
    """Same entity_id, different segment, must appear as two distinct series."""

    collector = SmartDecisionCollector()
    sim_identity = _identity(segment="simulator")
    real_identity = _identity(segment="real")
    collector.update([_view(sim_identity, anomalous=True, mode="alert"), _view(real_identity, anomalous=False, mode="alert")])

    text = generate_latest(build_registry(collector)).decode("utf-8")
    families = _parse(text)
    samples = families["smart_monitor_evaluation_timestamp_seconds"].samples
    segments = {sample.labels["segment"] for sample in samples}
    assert segments == {"simulator", "real"}
    assert len(samples) == 2


def test_update_overwrites_prior_view_for_same_identity() -> None:
    collector = SmartDecisionCollector()
    identity = _identity()
    collector.update([_view(identity, anomalous=False, mode="alert")])
    collector.update([_view(identity, anomalous=False, mode="shadow")])

    assert len(collector.decisions) == 1
    assert collector.decisions[0].owns_action is False
