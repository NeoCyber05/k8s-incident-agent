"""Prometheus exposition of committed smart-alerting decisions (Task 8).

``SmartDecisionCollector`` is a custom ``prometheus_client`` collector, in
the same shape as ``its/collector/exporter.py``'s ``FieldMetricsCollector``:
``update()`` is called by the worker's tick loop, ``collect()`` re-serializes
whatever was last published whenever Prometheus scrapes port 9107. There is
no query endpoint here and no way to make this module run arbitrary PromQL
or reach out to any other service -- ``collect()`` only ever replays data
the worker already durably committed via
``k8s_incident_agent.detection.smart.repository.SmartMonitorRepository``.

Label contract (design doc section 9, "Bridge Prometheus -> Alertmanager ->
RCA"): stable identity labels only -- source_id, segment, environment,
application_id, monitor_id, entity_id, site, scope_type, service,
signal_family. ``segment`` is included specifically so a simulator-segment
series and a real-segment series for the same ``entity_id`` can never
collide into one time series (see ``tests/unit/detection/smart/
test_exporter.py::test_simulator_and_real_segment_do_not_collide``).
Model version, score/ETA numbers, and raw evidence payloads are
deliberately never label values (unbounded cardinality / potential secret
leakage) -- they ride as metric *values* (``smart_monitor_score`` etc.) or
stay out of the exporter entirely, in the evidence/annotation path Task 9
builds on top of ``SmartMonitorRepository.resolve_snapshot``.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Mapping, Optional

from prometheus_client import CollectorRegistry
from prometheus_client.core import GaugeMetricFamily, Metric

from k8s_incident_agent.detection.smart.models import AlarmPhase, AlarmState, DataStatus, EvaluationResult
from k8s_incident_agent.detection.smart.repository import MonitorIdentity

__all__ = ["SmartAlarmView", "SmartDecisionCollector", "build_registry"]

_IDENTITY_LABELS = [
    "source_id",
    "segment",
    "environment",
    "application_id",
    "monitor_id",
    "entity_id",
    "site",
    "scope_type",
    "service",
    "signal_family",
]

# (details key -> (metric name, help text)). Each is exported only when the
# key is present in ``result.details`` *and* is a finite number -- an
# absent/invalid bound is represented by omitting the sample entirely, never
# by a fake ``0`` sentinel (design doc section 9 / Task 8 checklist).
_NUMERIC_DETAIL_METRICS: dict[str, tuple[str, str]] = {
    "observed": ("smart_monitor_observed_value", "Latest observed value used for this evaluation."),
    "baseline": ("smart_monitor_baseline_value", "Learned baseline value for this evaluation."),
    "lower": ("smart_monitor_lower_bound", "Lower acceptable bound, when computable."),
    "upper": ("smart_monitor_upper_bound", "Upper acceptable bound, when computable."),
    "score": ("smart_monitor_score", "Algorithm anomaly/outlier score (unitless, not a label)."),
    "slope": ("smart_monitor_forecast_slope", "Fitted forecast slope (unit/second)."),
    "limit": ("smart_monitor_forecast_limit", "Forecast crossing limit."),
    "eta_seconds": ("smart_monitor_forecast_eta_seconds", "Forecast seconds-until-crossing, when valid."),
    "prediction_lower": ("smart_monitor_forecast_lower_bound", "Forecast prediction interval lower bound."),
    "prediction_upper": ("smart_monitor_forecast_upper_bound", "Forecast prediction interval upper bound."),
    "hindcast_coverage": (
        "smart_monitor_forecast_hindcast_coverage",
        "Fraction of hindcast points that fell within the predicted interval.",
    ),
    "peer_median": ("smart_monitor_peer_median", "Peer group median value."),
    "peer_mad": ("smart_monitor_peer_mad", "Peer group median absolute deviation."),
    "peer_count": ("smart_monitor_peer_count", "Number of peers considered eligible."),
}


@dataclass(frozen=True, slots=True)
class SmartAlarmView:
    """Everything the exporter needs for one committed (monitor, series) decision.

    Built by the worker strictly *after* a successful
    ``SmartMonitorRepository.commit_evaluation`` (or, at startup, from
    ``load_exportable``) -- never from a locally-computed, not-yet-durable
    result. ``owns_action`` is true only for a monitor explicitly enabled in
    ``alert`` mode; a shadow monitor's view always carries ``owns_action =
    False`` so it never claims ownership of anything actionable.
    """

    identity: MonitorIdentity
    state: AlarmState
    result: EvaluationResult
    site: str = ""
    scope_type: str = ""
    service: str = ""
    signal_family: str = ""
    owns_action: bool = False

    def label_values(self) -> list[str]:
        return [
            self.identity.source_id,
            self.identity.segment,
            self.identity.environment,
            self.identity.application_id,
            self.identity.monitor_id,
            self.identity.entity_id,
            self.site,
            self.scope_type,
            self.service,
            self.signal_family,
        ]


def _finite_number(details: Optional[Mapping[str, object]], key: str) -> Optional[float]:
    if not details:
        return None
    value = details.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):  # NaN/Inf guard
        return None
    return value


class SmartDecisionCollector:
    """Thread-safe custom Prometheus collector for committed smart-alert decisions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._decisions: dict[MonitorIdentity, SmartAlarmView] = {}
        self._ready = False
        self._last_tick_completed_at: Optional[float] = None

    def update(self, decisions: Iterable[SmartAlarmView]) -> None:
        with self._lock:
            for view in decisions:
                self._decisions[view.identity] = view

    def remove(self, identity: MonitorIdentity) -> None:
        with self._lock:
            self._decisions.pop(identity, None)

    def set_ready(self, ready: bool) -> None:
        with self._lock:
            self._ready = bool(ready)

    def set_last_tick_completed(self, timestamp: float) -> None:
        with self._lock:
            self._last_tick_completed_at = timestamp

    @property
    def decisions(self) -> tuple[SmartAlarmView, ...]:
        with self._lock:
            return tuple(self._decisions.values())

    def collect(self) -> Iterator[Metric]:
        with self._lock:
            views = list(self._decisions.values())
            ready = self._ready
            last_tick = self._last_tick_completed_at

        # Worker-level health: "process alive" (ready) vs "last tick actually
        # completed" are deliberately two different metrics -- a worker can
        # be up but stuck (no recent tick) or down entirely (no scrape at
        # all), and whoever reads these must be able to tell those apart.
        worker_ready = GaugeMetricFamily(
            "smart_alert_worker_ready",
            "Smart alerting worker considers its database/inputs healthy (1) or not (0).",
        )
        worker_ready.add_metric([], 1.0 if ready else 0.0)
        yield worker_ready

        last_tick_metric = GaugeMetricFamily(
            "smart_alert_worker_last_tick_completed_timestamp_seconds",
            "Unix time the worker last finished a full evaluation tick "
            "(distinct from process/HTTP-server uptime).",
        )
        if last_tick is not None:
            last_tick_metric.add_metric([], last_tick)
        yield last_tick_metric

        alarm_active = GaugeMetricFamily(
            "smart_monitor_alarm_active",
            "Actionable smart-alert decision: 1 only for FIRING + alert-mode + not-disposed, 0 otherwise.",
            labels=_IDENTITY_LABELS,
        )
        retired = GaugeMetricFamily(
            "smart_monitor_retired",
            "Alarm is RETIRED_UNVERIFIED (1) because its monitor/config changed while unresolved; "
            "distinct from normal (0) or firing.",
            labels=_IDENTITY_LABELS,
        )
        data_ready = GaugeMetricFamily(
            "smart_monitor_data_ready",
            "This decision's input data was READY (1) at evaluation time, vs "
            "warming_up/stale/insufficient_data/error (0).",
            labels=_IDENTITY_LABELS,
        )
        evaluation_ts = GaugeMetricFamily(
            "smart_monitor_evaluation_timestamp_seconds",
            "Unix time of the underlying measurement this committed decision was evaluated from.",
            labels=_IDENTITY_LABELS,
        )
        owns_action = GaugeMetricFamily(
            "smart_monitor_owns_thermal_action",
            "This monitor is explicitly enabled in alert mode and owns actionable decisions (always 1 "
            "when present); omitted entirely for shadow monitors, which never claim ownership.",
            labels=_IDENTITY_LABELS,
        )

        numeric_families = {
            key: GaugeMetricFamily(name, help_text, labels=_IDENTITY_LABELS)
            for key, (name, help_text) in _NUMERIC_DETAIL_METRICS.items()
        }

        for view in views:
            labels = view.label_values()
            alarm_active.add_metric(labels, 1.0 if view.state.is_actionable else 0.0)
            retired.add_metric(labels, 1.0 if view.state.phase == AlarmPhase.RETIRED_UNVERIFIED else 0.0)
            data_ready.add_metric(labels, 1.0 if view.result.data_status == DataStatus.READY else 0.0)
            evaluation_ts.add_metric(labels, view.result.evaluated_at)
            if view.owns_action:
                owns_action.add_metric(labels, 1.0)
            for key, family in numeric_families.items():
                value = _finite_number(view.result.details, key)
                if value is not None:
                    family.add_metric(labels, value)

        yield from (alarm_active, retired, data_ready, evaluation_ts, owns_action)
        yield from numeric_families.values()


def build_registry(collector: SmartDecisionCollector) -> CollectorRegistry:
    registry = CollectorRegistry(auto_describe=False)
    registry.register(collector)
    return registry
