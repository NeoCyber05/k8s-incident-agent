"""ITS smart alerting: typed contracts and config validation (Task 1).

This package will grow to hold series alignment, the seasonal/forecast/
outlier detector core, the alarm lifecycle state machine, persistence, the
worker and the decision exporter (see
docs/superpowers/plans/2026-10-07-its-smart-alerting.md). Only the typed
contracts and config validation layer exist so far.
"""

from __future__ import annotations

from aiops_its.detection.smart.config import (
    AnomalySpec,
    ForecastSpec,
    MonitorSpec,
    OutlierSpec,
    load_monitors,
    parse_monitor,
)
from aiops_its.detection.smart.models import (
    AlarmPhase,
    AlarmState,
    DataStatus,
    EvaluationContext,
    EvaluationResult,
    Sample,
    Series,
    SeriesKey,
    serialize_evidence,
    validate_details,
)

__all__ = [
    "AnomalySpec",
    "ForecastSpec",
    "OutlierSpec",
    "MonitorSpec",
    "parse_monitor",
    "load_monitors",
    "AlarmPhase",
    "AlarmState",
    "DataStatus",
    "EvaluationContext",
    "EvaluationResult",
    "Sample",
    "Series",
    "SeriesKey",
    "serialize_evidence",
    "validate_details",
]
