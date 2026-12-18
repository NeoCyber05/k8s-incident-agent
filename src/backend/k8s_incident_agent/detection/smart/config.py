"""Validated monitor configuration for ITS smart alerting.

``MonitorSpec`` is a Pydantic v2 discriminated union on the ``kind`` field
(anomaly/forecast/outlier). Validation is strict: an invalid or inconsistent
monitor config raises ``ValueError`` with a named reason at parse time. There
is deliberately no permissive fallback — a malformed forecast config can
never silently parse as an anomaly config or vice versa, because ``kind`` and
the per-kind ``algorithm`` Literal are both part of the discriminated schema.

Only ``seasonal_robust``/``rolling_basic`` (anomaly), ``robust_linear``
(forecast) and ``peer_mad`` (outlier) are valid v1 algorithms (design doc
section 1/12). No other algorithm kind is accepted.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Annotated, Literal, Mapping, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator, model_validator

__all__ = [
    "AnomalySpec",
    "ForecastSpec",
    "OutlierSpec",
    "MonitorSpec",
    "parse_monitor",
    "load_monitors",
]

# Three full weekly cycles / daily cycles, per design doc section 5.
_MIN_RETENTION_DAYS = {"weekly": 21, "daily": 3}

_FORBIDDEN_PROBE_SEMANTICS = {"tcp_connect", "ping", "icmp", "connect_time"}


class _BaseMonitorSpec(BaseModel):
    """Shared properties for every monitor kind."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    monitor_id: str = Field(min_length=1)
    enabled: bool = True
    mode: Literal["shadow", "alert"] = "shadow"

    # Telemetry identity. source_id/segment must come from the telemetry
    # source catalog / inventory, never a fictional new source id.
    source_id: str = Field(min_length=1)
    segment: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    application_id: str = Field(min_length=1)
    entity_label: str = Field(min_length=1)

    expression: str = Field(min_length=1)
    value_type: Literal["gauge", "counter"] = "gauge"
    unit: str = Field(min_length=1)
    direction: Literal["above", "below", "both"]

    resolution_floor: float = Field(gt=0)
    evaluation_interval_seconds: int = Field(default=60, gt=0)
    timezone: str = "Asia/Ho_Chi_Minh"

    min_coverage_ratio: float = Field(default=0.8, ge=0.8, le=1.0)
    persistence_evaluations: int = Field(default=3, ge=1)
    recovery_evaluations: int = Field(default=5, ge=1)

    # Computed by parse_monitor() from the canonical validated JSON; never
    # supplied by the operator and never part of its own hash input.
    config_version: str = ""

    @field_validator("resolution_floor", mode="after")
    @classmethod
    def _resolution_floor_must_be_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError(f"resolution_floor must be finite, got {value!r}")
        return value


class AnomalySpec(_BaseMonitorSpec):
    """Scheduled-behavior anomaly monitor (seasonal_robust/rolling_basic)."""

    kind: Literal["anomaly"] = "anomaly"
    algorithm: Literal["seasonal_robust", "rolling_basic"]

    seasonality: Literal["daily", "weekly"] | None = None
    slot_minutes: int = Field(default=15, gt=0, le=60)
    sensitivity: float = Field(gt=0)
    retention_days: int | None = Field(default=None, gt=0)
    rolling_window_evaluations: int | None = Field(default=None, gt=0)

    @field_validator("sensitivity", mode="after")
    @classmethod
    def _sensitivity_must_be_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError(f"sensitivity must be finite, got {value!r}")
        return value

    @model_validator(mode="after")
    def _check_algorithm_contract(self) -> "AnomalySpec":
        if self.algorithm == "seasonal_robust":
            if self.seasonality is None:
                raise ValueError("seasonal_robust requires seasonality (daily|weekly)")
            min_days = _MIN_RETENTION_DAYS[self.seasonality]
            if self.retention_days is None or self.retention_days < min_days:
                raise ValueError(
                    f"seasonal_robust with seasonality={self.seasonality!r} requires "
                    f"retention_days >= {min_days} (three full cycles)"
                )
        else:  # rolling_basic
            if self.seasonality is not None:
                raise ValueError("rolling_basic must not set seasonality; it has no calendar baseline")
            if not self.rolling_window_evaluations:
                raise ValueError("rolling_basic requires rolling_window_evaluations > 0")
        return self


class ForecastSpec(_BaseMonitorSpec):
    """Limit-crossing forecast monitor (robust_linear)."""

    kind: Literal["forecast"] = "forecast"
    algorithm: Literal["robust_linear"]

    metric_family: Literal["thermal", "storage", "network", "memory", "resource"]
    limit: float | None = None
    limit_source: str = Field(min_length=1)
    fit_window_seconds: int = Field(gt=0)
    horizon_seconds: int = Field(gt=0)
    volume_labels: tuple[str, ...] = ()
    hindcast_min_coverage_ratio: float = Field(default=0.8, ge=0.8, le=1.0)

    # Required when enabled=False: the operator-facing reason this monitor
    # cannot be activated yet (e.g. "missing_storage_telemetry").
    activation_reason: str | None = None

    @field_validator("limit", mode="after")
    @classmethod
    def _limit_must_be_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError(f"limit must be finite, got {value!r}")
        return value

    @model_validator(mode="after")
    def _check_limit_and_horizon(self) -> "ForecastSpec":
        if self.horizon_seconds > self.fit_window_seconds * 10:
            raise ValueError(
                "horizon_seconds must not exceed 10x fit_window_seconds "
                f"(got horizon={self.horizon_seconds}, fit_window={self.fit_window_seconds})"
            )
        if self.enabled:
            if self.limit is None:
                raise ValueError("enabled forecast monitor requires a limit")
            if self.metric_family == "storage" and not self.volume_labels:
                raise ValueError(
                    "storage forecast monitor requires volume/mount identity labels "
                    "(volume_labels) in addition to a limit"
                )
        else:
            if not self.activation_reason:
                raise ValueError("disabled forecast monitor requires an explicit activation_reason")
        return self


class OutlierSpec(_BaseMonitorSpec):
    """Peer-group outlier monitor (peer_mad)."""

    kind: Literal["outlier"] = "outlier"
    algorithm: Literal["peer_mad"]

    group_fields: tuple[str, ...] = Field(min_length=1)
    probe_semantics: str = Field(min_length=1)
    sensitivity: float = Field(gt=0)
    min_peers: int = Field(default=4, ge=2)
    window_seconds: int = Field(default=300, gt=0)

    @field_validator("sensitivity", mode="after")
    @classmethod
    def _sensitivity_must_be_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError(f"sensitivity must be finite, got {value!r}")
        return value

    @model_validator(mode="after")
    def _check_group_and_semantics(self) -> "OutlierSpec":
        if self.probe_semantics.lower() in _FORBIDDEN_PROBE_SEMANTICS:
            raise ValueError(
                f"probe_semantics={self.probe_semantics!r} is not a valid application-level "
                "measurement; TCP connect time/ping must not be labeled as latency"
            )
        return self


MonitorSpec = Annotated[Union[AnomalySpec, ForecastSpec, OutlierSpec], Field(discriminator="kind")]

_MONITOR_ADAPTER: TypeAdapter = TypeAdapter(MonitorSpec)


def parse_monitor(body: Mapping[str, object]) -> AnomalySpec | ForecastSpec | OutlierSpec:
    """Validate ``body`` into a MonitorSpec and stamp its config_version.

    Raises ValueError with a specific reason on any invalid or inconsistent
    config; never coerces an invalid monitor into a different algorithm kind.
    """

    try:
        spec = _MONITOR_ADAPTER.validate_python(dict(body))
    except ValidationError as exc:
        raise ValueError(f"invalid monitor config: {exc}") from exc

    canonical = spec.model_dump_json(exclude={"config_version"})
    config_version = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return spec.model_copy(update={"config_version": config_version})


def load_monitors(path: Path) -> tuple[AnomalySpec | ForecastSpec | OutlierSpec, ...]:
    """Load and validate all monitor configs declared in a YAML file.

    The file must contain a top-level ``monitors`` list. Raises ValueError on
    any invalid monitor or on duplicate monitor_id values.
    """

    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if isinstance(raw, Mapping):
        bodies = raw.get("monitors")
    else:
        bodies = raw
    if not isinstance(bodies, list):
        raise ValueError(f"{path}: expected a top-level 'monitors' list")

    specs: list[AnomalySpec | ForecastSpec | OutlierSpec] = []
    seen_ids: set[str] = set()
    for body in bodies:
        spec = parse_monitor(body)
        if spec.monitor_id in seen_ids:
            raise ValueError(f"duplicate monitor_id in {path}: {spec.monitor_id!r}")
        seen_ids.add(spec.monitor_id)
        specs.append(spec)
    return tuple(specs)
