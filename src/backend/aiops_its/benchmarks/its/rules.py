"""Python mirror of infra/local/prometheus/its_rules.yml for the offline benchmark.

Simple ``metric{matchers} OP number`` rules are parsed straight from the YAML
(thresholds and ``for`` follow edits automatically). Rules that use joins or
regressions are mirrored by hand in ``COMPLEX_RULES``; their constants are
pinned by ``COMPLEX_RULE_MARKERS`` and checked against the YAML by a contract
test, so a threshold change in PromQL fails the test suite instead of
silently skewing benchmark numbers.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
import operator
from pathlib import Path
import re
from typing import Any

import yaml

from aiops_its.benchmarks.its.models import FiredAlert
from aiops_its.benchmarks.its.series import SeriesStore, deriv, predict_linear
from aiops_its.its.topology import Topology

REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_RULES_PATH = REPO_ROOT / "infra" / "local" / "prometheus" / "its_rules.yml"

# Production scrape interval of the its-devices job; count_over_time thresholds
# are converted to window coverage so the mirror is independent of step size.
PROD_SCRAPE_INTERVAL_S = 2.0
LENS_MIN_COVERAGE_S = (120 - 1) * PROD_SCRAPE_INTERVAL_S

UNSUPPORTED_RULES: frozenset[str] = frozenset()

LabelSet = dict[str, str]
Condition = Callable[[SeriesStore], list[LabelSet]]

_SIMPLE_RE = re.compile(
    r"^\s*(?P<metric>[a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(?P<matchers>[^}]*)\})?\s*(?P<op>==|!=|>=|<=|>|<)\s*(?P<value>-?[0-9.]+)\s*$"
)
_MATCHER_RE = re.compile(r'(\w+)\s*(!=|=)\s*"([^"]*)"')
_TEMPLATE_RE = re.compile(r"\{\{\s*\$labels\.(\w+)\s*\}\}")
_OPS: dict[str, Callable[[float, float], bool]] = {
    "==": operator.eq,
    "!=": operator.ne,
    ">": operator.gt,
    "<": operator.lt,
    ">=": operator.ge,
    "<=": operator.le,
}


class RuleMirrorError(ValueError):
    """Raised when an ITS rule cannot be evaluated by the offline mirror."""


@dataclass(frozen=True)
class RuleSpec:
    name: str
    expr: str
    for_seconds: float
    labels: Mapping[str, str] = field(default_factory=dict)


def parse_duration(text: Any) -> float:
    if not text:
        return 0.0
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)", str(text).strip())
    if not match:
        raise RuleMirrorError(f"unsupported duration {text!r}")
    value, unit = float(match.group(1)), match.group(2)
    return value * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]


def load_rule_specs(path: str | Path | None = None) -> dict[str, RuleSpec]:
    with Path(path or DEFAULT_RULES_PATH).open("r", encoding="utf-8") as stream:
        document = yaml.safe_load(stream) or {}
    specs: dict[str, RuleSpec] = {}
    for group in document.get("groups") or []:
        for rule in group.get("rules") or []:
            if "alert" not in rule:
                continue
            name = str(rule["alert"])
            specs[name] = RuleSpec(
                name=name,
                expr=str(rule.get("expr") or ""),
                for_seconds=parse_duration(rule.get("for")),
                labels={str(k): str(v) for k, v in (rule.get("labels") or {}).items()},
            )
    return specs


# -- simple threshold rules --------------------------------------------------


def _simple_condition(spec: RuleSpec) -> Condition | None:
    match = _SIMPLE_RE.match(" ".join(spec.expr.split()))
    if not match:
        return None
    metric = match.group("metric")
    matchers = _MATCHER_RE.findall(match.group("matchers") or "")
    compare = _OPS[match.group("op")]
    threshold = float(match.group("value"))

    def condition(store: SeriesStore) -> list[LabelSet]:
        out = []
        for sample in store.instant(metric):
            if all((sample.labels.get(key) == value) == (op == "=") for key, op, value in matchers):
                if compare(sample.value, threshold):
                    out.append(dict(sample.labels))
        return out

    return condition


# -- hand-mirrored rules -----------------------------------------------------


def _metric_breaches(store: SeriesStore, level: str) -> dict[Any, LabelSet]:
    thresholds: dict[tuple[str, str], list[tuple[str, float, str, str, str]]] = {}
    for sample in store.instant("its_device_metric_threshold"):
        if sample.labels.get("level") != level:
            continue
        key = (sample.labels.get("device_id", ""), sample.labels.get("metric", ""))
        thresholds.setdefault(key, []).append(
            (sample.labels.get("direction", ""), sample.value, sample.labels.get("label_vi", ""), sample.labels.get("unit", ""), sample.labels.get("meaning", "device_health"))
        )
    breaches: dict[Any, LabelSet] = {}
    for sample in store.instant("its_device_metric"):
        key = (sample.labels.get("device_id", ""), sample.labels.get("metric", ""))
        for direction, limit, label_vi, unit, meaning in thresholds.get(key, ()):
            if (direction == "above" and sample.value > limit) or (direction == "below" and sample.value < limit):
                breaches[sample.key] = {**sample.labels, "label_vi": label_vi, "unit": unit, "meaning": meaning}
    return breaches


def _device_metric_critical(store: SeriesStore) -> list[LabelSet]:
    return list(_metric_breaches(store, "critical").values())


def _device_metric_warning(store: SeriesStore) -> list[LabelSet]:
    critical = _metric_breaches(store, "critical")
    return [labels for key, labels in _metric_breaches(store, "warning").items() if key not in critical]


def _overheat_predicted(store: SeriesStore) -> list[LabelSet]:
    out = []
    for sample in store.instant("its_cabinet_temperature_celsius"):
        points = store.window(sample, 180)
        forecast = predict_linear(points, 600, store.now)
        slope = deriv(points)
        if forecast is not None and slope is not None and forecast > 65 and sample.value > 40 and slope > 0.005:
            out.append(dict(sample.labels))
    return out


def _lens_degradation_predicted(store: SeriesStore) -> list[LabelSet]:
    baselines = {s.labels.get("device_id"): s.value for s in store.instant("its_camera_bitrate_baseline_kbps")}
    out = []
    for sample in store.instant("its_camera_bitrate_kbps"):
        baseline = baselines.get(sample.labels.get("device_id"))
        if not baseline:
            continue
        long_window = store.window(sample, 900)
        if not long_window or long_window[-1][0] - long_window[0][0] < LENS_MIN_COVERAGE_S:
            continue
        forecast = predict_linear(long_window, 3600, store.now)
        short_window = store.window(sample, 300)
        average = sum(value for _, value in short_window) / len(short_window)
        if forecast is not None and forecast < 0.6 * baseline and average < 0.9 * baseline:
            out.append(dict(sample.labels))
    return out


def _ups_exhaustion_predicted(store: SeriesStore) -> list[LabelSet]:
    batteries = {s.labels.get("cabinet_id"): s for s in store.instant("its_cabinet_ups_battery_ratio")}
    out = []
    for sample in store.instant("its_cabinet_power_supply_ok"):
        battery = batteries.get(sample.labels.get("cabinet_id"))
        if sample.value != 0 or battery is None or battery.value <= 0:
            continue
        forecast = predict_linear(store.window(battery, 180), 600, store.now)
        if forecast is not None and forecast <= 0:
            out.append(dict(sample.labels))
    return out


def _collector_down(store: SeriesStore) -> list[LabelSet]:
    polls = store.instant("its_collector_last_poll_timestamp_seconds")
    if polls and store.now - max(sample.value for sample in polls) > 60:
        return [{"job": "its-devices"}]
    return []


COMPLEX_RULES: dict[str, Condition] = {
    "ITSDeviceMetricCritical": _device_metric_critical,
    "ITSDeviceMetricWarning": _device_metric_warning,
    "ITSCabinetOverheatPredicted": _overheat_predicted,
    "ITSCameraLensDegradationPredicted": _lens_degradation_predicted,
    "ITSCabinetUpsExhaustionPredicted": _ups_exhaustion_predicted,
    "ITSCollectorDown": _collector_down,
}

COMPLEX_RULE_MARKERS: dict[str, tuple[str, ...]] = {
    "ITSDeviceMetricCritical": ('level="critical"', 'direction="above"', 'direction="below"'),
    "ITSDeviceMetricWarning": ('level="warning"', "unless on(device_id, metric)"),
    "ITSCabinetOverheatPredicted": ("[3m], 600) > 65", "> 40", "[3m]) > 0.005"),
    "ITSCameraLensDegradationPredicted": ("[15m], 3600)", "0.6 *", "[5m])", "0.9 *", ">= 120"),
    "ITSCabinetUpsExhaustionPredicted": ("its_cabinet_power_supply_ok == 0", "> 0", "[3m], 600) <= 0"),
    "ITSCollectorDown": ("its_collector_last_poll_timestamp_seconds", "> 60"),
}


def build_condition(spec: RuleSpec) -> Condition:
    if spec.name in COMPLEX_RULES:
        return COMPLEX_RULES[spec.name]
    simple = _simple_condition(spec)
    if simple is None:
        raise RuleMirrorError(f"rule {spec.name} is neither a simple threshold nor mirrored in COMPLEX_RULES")
    return simple


# -- evaluator ---------------------------------------------------------------


@dataclass
class _Active:
    alert_id: str
    name: str
    labels: LabelSet
    active_at: float
    fired_at: float | None = None


def _render(value: str, labels: Mapping[str, str]) -> str:
    return _TEMPLATE_RE.sub(lambda match: labels.get(match.group(1), ""), value)


class AlertRuleEvaluator:
    """Prometheus alerting semantics: pending -> firing after ``for``, resolved when false."""

    def __init__(self, specs: Mapping[str, RuleSpec], topology: Topology) -> None:
        self.specs = dict(specs)
        self.topology = topology
        self.conditions = {name: build_condition(spec) for name, spec in self.specs.items() if name not in UNSUPPORTED_RULES}
        self._active: dict[tuple[str, tuple[tuple[str, str], ...]], _Active] = {}
        self._fired: list[FiredAlert] = []
        self._index: dict[str, int] = {}
        self._counter = 0
        self.last_change = 0.0

    @property
    def pending(self) -> bool:
        return any(state.fired_at is None for state in self._active.values())

    def alerts(self) -> list[FiredAlert]:
        return list(self._fired)

    def evaluate(self, store: SeriesStore, t: float) -> list[FiredAlert]:
        newly: list[FiredAlert] = []
        seen = set()
        for name, condition in self.conditions.items():
            spec = self.specs[name]
            for labels in condition(store):
                key = (name, tuple(sorted(labels.items())))
                seen.add(key)
                state = self._active.get(key)
                if state is None:
                    self._counter += 1
                    state = self._active[key] = _Active(f"a{self._counter:05d}", name, labels, t)
                if state.fired_at is None and t - state.active_at >= spec.for_seconds:
                    state.fired_at = t
                    alert = self._to_alert(state, spec)
                    self._index[alert.alert_id] = len(self._fired)
                    self._fired.append(alert)
                    newly.append(alert)
                    self.last_change = t
        for key in [key for key in self._active if key not in seen]:
            state = self._active.pop(key)
            if state.fired_at is not None:
                index = self._index[state.alert_id]
                self._fired[index] = replace(self._fired[index], resolved_at=t)
                self.last_change = t
        return newly

    def _to_alert(self, state: _Active, spec: RuleSpec) -> FiredAlert:
        labels = {**state.labels, **{key: _render(value, state.labels) for key, value in spec.labels.items()}}
        node = self.topology.node_for_labels(labels)
        site = labels.get("site") or (node.site_id if node is not None else None)
        return FiredAlert(
            alert_id=state.alert_id,
            name=state.name,
            labels=labels,
            node_id=node.id if node is not None else None,
            site=site,
            active_at=state.active_at,
            fired_at=float(state.fired_at or 0.0),
        )
