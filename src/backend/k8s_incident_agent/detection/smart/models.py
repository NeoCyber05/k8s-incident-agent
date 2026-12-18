"""Typed identity/input/result/state contracts for ITS smart alerting.

These are pure, framework-free data shapes. Prometheus querying, statistical
algorithms, the worker and the database are adapters built on top of them in
later tasks; nothing here performs I/O.

Field names and shapes are a cross-task contract: later tasks (series
alignment, seasonal/forecast/outlier algorithms, lifecycle state machine,
persistence, worker, Prometheus rules) depend on these exact names. Do not
rename fields without updating every consumer.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping

__all__ = [
    "Sample",
    "SeriesKey",
    "Series",
    "EvaluationContext",
    "DataStatus",
    "EvaluationResult",
    "AlarmPhase",
    "AlarmState",
    "MAX_EVIDENCE_BYTES",
    "validate_details",
    "serialize_evidence",
]


def _require_finite(name: str, value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class Sample:
    """One observation at a UTC epoch-second timestamp.

    Only finite timestamps/values are representable; NaN/Inf samples must be
    rejected by producers before constructing a Sample.
    """

    timestamp: float
    value: float

    def __post_init__(self) -> None:
        _require_finite("Sample.timestamp", self.timestamp)
        _require_finite("Sample.value", self.value)


@dataclass(frozen=True, slots=True)
class SeriesKey:
    """Identity of a normalized series.

    Normalization is (source_id, segment, environment, application_id,
    metric, entity_id, labels) per the design doc section 4. ``segment``
    distinguishes the simulator telemetry source from inventory-derived real
    segments; it must never be invented as a new fictional telemetry source.
    """

    source_id: str
    segment: str
    environment: str
    application_id: str
    metric: str
    entity_id: str
    labels: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        for name in ("source_id", "segment", "environment", "application_id", "metric", "entity_id"):
            if not getattr(self, name):
                raise ValueError(f"SeriesKey.{name} must be non-empty")


@dataclass(frozen=True, slots=True)
class Series:
    """A normalized, already-aligned time series for one SeriesKey."""

    key: SeriesKey
    samples: tuple[Sample, ...]
    unit: str
    observed_at: float | None
    metadata: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EvaluationContext:
    """Clock and training boundaries for one evaluation tick.

    ``maintenance`` is a tuple of (start, end) UTC epoch-second windows to
    exclude from training/scoring.
    """

    evaluated_at: float
    training_cutoff: float
    maintenance: tuple[tuple[float, float], ...] = ()


class DataStatus(str, Enum):
    """Data quality/availability of an evaluation. Missing data is never READY."""

    READY = "ready"
    WARMING_UP = "warming_up"
    INSUFFICIENT_DATA = "insufficient_data"
    STALE = "stale"
    ERROR = "error"


MAX_EVIDENCE_BYTES = 32 * 1024

# Per-kind required detail fields. Anything outside these plus the
# deterministic "extra" keys is still allowed, but these must be present so
# RCA evidence adapters have a stable contract to read.
_ANOMALY_DETAIL_KEYS = {"baseline", "lower", "upper", "score"}
_FORECAST_DETAIL_KEYS = {"slope", "limit", "eta_seconds", "prediction_lower", "prediction_upper", "hindcast_coverage"}
_OUTLIER_DETAIL_KEYS = {"peer_ids", "peer_count", "peer_median", "peer_mad", "score"}

_DETAIL_SCHEMAS: dict[str, set[str]] = {
    "anomaly": _ANOMALY_DETAIL_KEYS,
    "forecast": _FORECAST_DETAIL_KEYS,
    "outlier": _OUTLIER_DETAIL_KEYS,
}

# Substrings that must never appear in an evidence key or stringified value.
# This is a best-effort guard, not a secret scanner; producers must still
# avoid putting URLs/tokens/credentials in details.
_FORBIDDEN_SUBSTRINGS = ("http://", "https://", "token", "password", "secret", "authorization", "credential", "api_key", "apikey")


def validate_details(kind: str, details: Mapping[str, object]) -> None:
    """Validate that ``details`` matches the schema for ``kind`` and is safe.

    Raises ValueError naming the specific problem; never silently drops or
    coerces fields.
    """

    if kind not in _DETAIL_SCHEMAS:
        raise ValueError(f"unknown monitor kind for details validation: {kind!r}")
    required = _DETAIL_SCHEMAS[kind]
    missing = required - set(details)
    if missing:
        raise ValueError(f"{kind} details missing required fields: {sorted(missing)}")
    _scan_for_secrets(details)


def _scan_for_secrets(details: Mapping[str, object]) -> None:
    for raw_key, raw_value in details.items():
        haystacks = (str(raw_key).lower(), str(raw_value).lower())
        for haystack in haystacks:
            for needle in _FORBIDDEN_SUBSTRINGS:
                if needle in haystack:
                    raise ValueError(f"details field {raw_key!r} looks like it contains a URL/token/credential")


def serialize_evidence(details: Mapping[str, object], *, max_bytes: int = MAX_EVIDENCE_BYTES) -> dict[str, object]:
    """Serialize ``details`` deterministically, bounded to ``max_bytes``.

    Field selection order is the sorted key order, which is deterministic
    across runs. If the serialized payload would exceed ``max_bytes``, the
    lowest-priority (alphabetically last) fields are dropped first and an
    ``omitted_count`` key records how many fields were cut.
    """

    ordered_keys = sorted(details)
    kept: dict[str, object] = {}
    omitted = 0
    for key in ordered_keys:
        candidate = dict(kept)
        candidate[key] = details[key]
        probe = dict(candidate)
        probe["omitted_count"] = omitted
        encoded = json.dumps(probe, sort_keys=True, default=str).encode("utf-8")
        if len(encoded) > max_bytes:
            omitted += 1
            continue
        kept = candidate
    if omitted:
        kept["omitted_count"] = omitted
    return kept


class AlarmPhase(str, Enum):
    """Lifecycle phase of an alarm state (design doc section 8).

    ``RETIRED_UNVERIFIED`` is Task 6's addition to the base NORMAL -> PENDING
    -> FIRING -> RECOVERING -> NORMAL cycle: it is where an *unresolved*
    (PENDING/FIRING/RECOVERING) alarm goes when its monitor's config/mode
    changes or the monitor/entity is disabled/deleted, instead of being
    silently cleared or dropped. It only ever leaves this phase via an
    explicit operator disposition (``lifecycle.dispose_retired``) or a
    freshly-verified-normal observation (``lifecycle.advance_alarm``) --
    never automatically just because time passed.
    """

    NORMAL = "normal"
    PENDING = "pending"
    FIRING = "firing"
    RECOVERING = "recovering"
    RETIRED_UNVERIFIED = "retired_unverified"


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Outcome of evaluating one monitor against one series at one tick."""

    key: SeriesKey
    monitor_id: str
    config_version: str
    model_version: str
    evaluated_at: float
    data_status: DataStatus
    anomalous: bool | None
    reason: str
    details: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AlarmState:
    """Durable alarm state for one (monitor, series) pair.

    ``revision`` is a monotonically increasing optimistic-concurrency token
    bumped on every committed transition; ``mode``/``config_version`` are
    carried so a config change can be detected and demoted to WARMING_UP by
    later tasks without losing provenance of the prior episode.

    ``last_observation_id`` is the identity of the last underlying
    *measurement* (not worker tick) this state advanced on (Task 6's
    ``lifecycle.advance_alarm``); it is what lets a repeated or out-of-order
    observation be told apart from a genuinely new one. ``disposed`` is set
    only by an explicit operator action or a freshly-verified-normal
    observation on a ``RETIRED_UNVERIFIED`` alarm (``lifecycle.
    dispose_retired``/``advance_alarm``); it is the seam Task 7 uses to decide
    an alarm is safe to archive, never flipped automatically by the passage
    of time alone.

    ``is_actionable`` is the single place that decides whether an alarm may
    be externally surfaced (exported/alerted on): a ``shadow``-mode monitor
    runs the exact same NORMAL/PENDING/FIRING/RECOVERING state machine as an
    ``alert``-mode one (so operators can see what *would* have fired), but
    its ``FIRING`` phase is never actionable while ``mode == "shadow"``.
    """

    key: SeriesKey
    monitor_id: str
    phase: AlarmPhase
    anomalous_streak: int
    normal_streak: int
    last_evaluated_at: float
    phase_changed_at: float
    revision: int
    mode: str
    config_version: str
    last_observation_id: str | None = None
    disposed: bool = False

    @property
    def is_actionable(self) -> bool:
        """True only for a real, exportable firing alarm: FIRING + alert mode + not disposed."""

        return self.phase == AlarmPhase.FIRING and self.mode == "alert" and not self.disposed
