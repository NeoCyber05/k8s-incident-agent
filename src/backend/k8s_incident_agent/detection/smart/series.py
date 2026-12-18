"""Pure series alignment, coverage and acquisition-binding validation.

Nothing here performs I/O. Prometheus acquisition (prometheus.py) builds on
top of these functions; the statistical algorithms in Tasks 3-5 consume the
``Series`` objects produced from ``prepare_series``.

Design doc section 4/5 constraints enforced here:

- Missing data is a masked bucket, never zero-filled: ``align_samples``
  reports ``None`` for an expected-but-absent bucket, and ``prepare_series``
  drops those buckets from the resulting ``Series.samples`` rather than
  inventing a value for them.
- Duplicate raw timestamps are a hard error, never silently deduped/averaged.
- A monitor's PromQL ``expression`` must be a bare raw-telemetry metric name
  so an entity-ID batch selector can be appended to it, and it must never
  read a smart-alerting decision/export metric (``its_smart_*``) — smart
  monitors only ever consume raw collector telemetry, never their own or
  another smart monitor's output.
"""

from __future__ import annotations

import math
import re
from typing import Mapping, Sequence

from k8s_incident_agent.detection.smart.config import AnomalySpec, ForecastSpec, OutlierSpec
from k8s_incident_agent.detection.smart.models import Sample, Series, SeriesKey

__all__ = [
    "SeriesValidationError",
    "SeriesBudgetExceeded",
    "EntityBindingError",
    "MAX_SERIES_PER_MONITOR",
    "MAX_POINTS_PER_SERIES_QUERY",
    "MAX_BATCH_SIZE",
    "MAX_LOOKBACK_SECONDS",
    "PER_QUERY_TIMEOUT_SECONDS",
    "QUERY_CONCURRENCY",
    "TOTAL_TICK_BUDGET_SECONDS",
    "CACHE_OVERLAP_ROLLUPS",
    "DECISION_METRIC_PREFIX",
    "align_samples",
    "coverage_ratio",
    "lookback_seconds",
    "entity_label_kind",
    "validate_expression",
    "validate_monitor_bindings",
    "build_query",
    "batched",
    "prepare_series",
]

# Design doc section 5 pilot defaults; global budgets, not per-monitor config.
MAX_SERIES_PER_MONITOR = 500
MAX_POINTS_PER_SERIES_QUERY = 50_000
MAX_BATCH_SIZE = 20
MAX_LOOKBACK_SECONDS = 28 * 24 * 3600.0
PER_QUERY_TIMEOUT_SECONDS = 10.0
QUERY_CONCURRENCY = 2
TOTAL_TICK_BUDGET_SECONDS = 45.0
CACHE_OVERLAP_ROLLUPS = 2

# Decision/exporter metrics (Task 8/9) all live under this prefix; a smart
# monitor must never bind its input expression to one of them.
DECISION_METRIC_PREFIX = "its_smart_"

_BARE_METRIC_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_KIND_BY_ENTITY_LABEL = {
    "service": "service",
    "pod": "pod",
    "deployment": "deployment",
    "node": "node",
    "namespace": "namespace",
    "container": "container",
    "device_id": "device",
    "cabinet_id": "cabinet",
    "switch_id": "switch",
    "uplink_id": "uplink",
}


class SeriesValidationError(ValueError):
    """A raw acquisition input is malformed, inconsistent, or unsafe to use."""


class SeriesBudgetExceeded(SeriesValidationError):
    """A monitor/query exceeded a cardinality or point-count budget."""


class EntityBindingError(SeriesValidationError):
    """A monitor expression/entity_label cannot be bound to a batched query."""


def align_samples(
    samples: Sequence[Sample],
    step_seconds: float,
) -> tuple[tuple[float, float | None], ...]:
    """Align ``samples`` onto a fixed ``step_seconds`` grid.

    Expected-but-absent buckets are reported as ``(timestamp, None)`` —
    never zero-filled. Duplicate input timestamps are rejected outright;
    callers must never silently dedupe or average them away.
    """

    if step_seconds <= 0:
        raise ValueError(f"step_seconds must be positive, got {step_seconds!r}")
    if not samples:
        return ()

    timestamps = [sample.timestamp for sample in samples]
    if len(set(timestamps)) != len(timestamps):
        raise ValueError("align_samples: duplicate timestamps in input samples")

    ordered = sorted(samples, key=lambda sample: sample.timestamp)
    start = ordered[0].timestamp
    end = ordered[-1].timestamp

    value_by_index: dict[int, float] = {}
    for sample in ordered:
        index = round((sample.timestamp - start) / step_seconds)
        snapped = start + index * step_seconds
        if abs(snapped - sample.timestamp) > 1e-6:
            raise ValueError(
                f"align_samples: timestamp {sample.timestamp!r} is not aligned to a "
                f"{step_seconds!r}s grid starting at {start!r}"
            )
        value_by_index[index] = sample.value

    bucket_count = round((end - start) / step_seconds) + 1
    return tuple(
        (start + index * step_seconds, value_by_index.get(index)) for index in range(bucket_count)
    )


def coverage_ratio(aligned: Sequence[tuple[float, float | None]]) -> float:
    """Fraction of expected distinct buckets that have a value, not raw point count."""

    if not aligned:
        return 0.0
    present = sum(1 for _, value in aligned if value is not None)
    return present / len(aligned)


def lookback_seconds(spec: AnomalySpec | ForecastSpec | OutlierSpec) -> float:
    """The per-kind history window a monitor needs, capped at the pilot's 28-day ceiling."""

    if isinstance(spec, AnomalySpec):
        if spec.algorithm == "seasonal_robust":
            raw = float(spec.retention_days or 0) * 86400.0
        else:
            raw = float(spec.rolling_window_evaluations or 0) * float(spec.evaluation_interval_seconds)
    elif isinstance(spec, ForecastSpec):
        raw = float(spec.fit_window_seconds)
    elif isinstance(spec, OutlierSpec):
        raw = float(spec.window_seconds)
    else:  # pragma: no cover - MonitorSpec is a closed union
        raise TypeError(f"lookback_seconds: unknown monitor spec type {type(spec)!r}")
    return min(raw, MAX_LOOKBACK_SECONDS)


def entity_label_kind(entity_label: str) -> str:
    """Map a monitor's ``entity_label`` to the inventory node kind it identifies.

    Raises ``EntityBindingError`` for any label not owned by the topology
    identity catalog (design doc section 4): a monitor must bind its entity
    batch to real inventory identity, never a free-text label.
    """

    kind = _KIND_BY_ENTITY_LABEL.get(entity_label)
    if kind is None:
        raise EntityBindingError(
            f"entity_label {entity_label!r} is not a recognized inventory identity label "
            f"(expected one of {sorted(_KIND_BY_ENTITY_LABEL)})"
        )
    return kind


def validate_expression(spec: AnomalySpec | ForecastSpec | OutlierSpec) -> None:
    """Validate that ``spec.expression`` can safely be batch-selected on entity IDs.

    Raises ``SeriesValidationError`` (at config/startup time, before any
    query is issued) if the expression is not a bare raw-telemetry metric
    name, or if it reads a smart-alerting decision/export metric.
    """

    expr = spec.expression.strip()
    if not _BARE_METRIC_RE.match(expr):
        raise SeriesValidationError(
            f"{spec.monitor_id}: expression {spec.expression!r} is not a bare metric name; "
            "cannot bind an entity-ID batch selector to it"
        )
    if expr.startswith(DECISION_METRIC_PREFIX):
        raise SeriesValidationError(
            f"{spec.monitor_id}: expression {spec.expression!r} reads a smart-alerting decision "
            "metric; smart monitors must only read raw telemetry, never their own or another "
            "smart monitor's output"
        )


def validate_monitor_bindings(specs: Sequence[AnomalySpec | ForecastSpec | OutlierSpec]) -> None:
    """Startup-time check: every enabled monitor can bind an entity batch.

    Intended to be called once when monitor configs are loaded (Task 8
    worker startup), so a malformed expression/entity_label fails before the
    worker ever issues an unbounded query.
    """

    for spec in specs:
        if not spec.enabled:
            continue
        validate_expression(spec)
        entity_label_kind(spec.entity_label)


def build_query(spec: AnomalySpec | ForecastSpec | OutlierSpec, entity_ids: Sequence[str]) -> str:
    """Render an escaped PromQL selector binding ``spec.expression`` to at most 20 entity IDs."""

    if not entity_ids:
        raise EntityBindingError(f"{spec.monitor_id}: no entity IDs to bind a query to")
    if len(entity_ids) > MAX_BATCH_SIZE:
        raise SeriesBudgetExceeded(
            f"{spec.monitor_id}: batch of {len(entity_ids)} entity IDs exceeds max {MAX_BATCH_SIZE}"
        )
    validate_expression(spec)
    pattern = "|".join(re.escape(str(entity_id)) for entity_id in sorted(set(entity_ids)))
    return f'{spec.expression}{{{spec.entity_label}=~"{pattern}"}}'


def batched(items: Sequence[str], size: int) -> list[tuple[str, ...]]:
    """Split ``items`` into fixed-size batches, preserving order."""

    if size <= 0:
        raise ValueError(f"batched: size must be positive, got {size!r}")
    return [tuple(items[index : index + size]) for index in range(0, len(items), size)]


def prepare_series(
    items: list[dict],
    spec: AnomalySpec | ForecastSpec | OutlierSpec,
    ctx: "object",
    metadata: Mapping[str, Mapping[str, object]],
) -> tuple[Series, ...]:
    """Normalize raw Prometheus ``query_range`` result rows into aligned ``Series``.

    ``items`` is the raw ``data.result`` list from a Prometheus query_range
    response: each row has a ``metric`` label dict (including the monitor's
    ``entity_label``) and a ``values`` list of ``[timestamp, value_str]``
    pairs. ``metadata`` maps entity_id -> inventory-derived metadata (at
    least ``device_type``/``model``/``site``/``probe_semantics`` as known).
    """

    if len(items) > MAX_SERIES_PER_MONITOR:
        raise SeriesBudgetExceeded(
            f"{spec.monitor_id}: query returned {len(items)} series, exceeds max {MAX_SERIES_PER_MONITOR}"
        )

    fingerprints: dict[str, tuple[tuple[str, str], ...]] = {}
    series_list: list[Series] = []

    for item in items:
        labels = dict(item.get("metric", {}))
        entity_id = labels.get(spec.entity_label)
        if not entity_id:
            raise SeriesValidationError(
                f"{spec.monitor_id}: query result is missing entity label {spec.entity_label!r}: {labels!r}"
            )
        entity_id = str(entity_id)

        fingerprint = tuple(sorted(labels.items()))
        previous_fingerprint = fingerprints.get(entity_id)
        if previous_fingerprint is not None and previous_fingerprint != fingerprint:
            raise SeriesValidationError(
                f"{spec.monitor_id}: entity_id {entity_id!r} appears with conflicting label sets "
                "(same ID reused across different telemetry sources); refusing to merge"
            )
        fingerprints[entity_id] = fingerprint

        reported_unit = labels.get("unit")
        if reported_unit and reported_unit != spec.unit:
            raise SeriesValidationError(
                f"{spec.monitor_id}: entity {entity_id!r} reports unit {reported_unit!r}, "
                f"expected {spec.unit!r}"
            )

        entity_meta = dict(metadata.get(entity_id) or {})
        if isinstance(spec, OutlierSpec) and "model" in spec.group_fields and not entity_meta.get("model"):
            raise SeriesValidationError(
                f"{spec.monitor_id}: entity {entity_id!r} has no known model in inventory metadata; "
                "required for peer grouping"
            )

        raw_values = item.get("values", [])
        if len(raw_values) > MAX_POINTS_PER_SERIES_QUERY:
            raise SeriesBudgetExceeded(
                f"{spec.monitor_id}: entity {entity_id!r} returned {len(raw_values)} points, "
                f"exceeds max {MAX_POINTS_PER_SERIES_QUERY} points/series/query"
            )

        samples: list[Sample] = []
        for raw_timestamp, raw_value in raw_values:
            value = float(raw_value)
            if not math.isfinite(value):
                raise SeriesValidationError(
                    f"{spec.monitor_id}: entity {entity_id!r} returned a non-finite value "
                    f"({raw_value!r}) at {raw_timestamp!r}"
                )
            samples.append(Sample(float(raw_timestamp), value))

        aligned = align_samples(tuple(samples), float(spec.evaluation_interval_seconds))
        masked_samples = tuple(Sample(ts, value) for ts, value in aligned if value is not None)
        ratio = coverage_ratio(aligned)

        key = SeriesKey(
            spec.source_id,
            spec.segment,
            spec.environment,
            spec.application_id,
            spec.expression,
            entity_id,
            (),
        )
        series_metadata: dict[str, str] = {"coverage_ratio": f"{ratio:.4f}"}
        for meta_key in ("device_type", "model", "site", "probe_semantics"):
            if entity_meta.get(meta_key):
                series_metadata[meta_key] = str(entity_meta[meta_key])

        observed_at = masked_samples[-1].timestamp if masked_samples else None
        series_list.append(Series(key, masked_samples, spec.unit, observed_at, series_metadata))

    return tuple(series_list)
