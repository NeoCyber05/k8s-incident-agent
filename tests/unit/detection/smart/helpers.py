"""Shared test factories for detection/smart. Imported by Tasks 1-12.

Signatures here are a cross-task contract: later tasks' tests import these
exact factory names/signatures, so do not change them casually.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from k8s_incident_agent.detection.smart.config import AnomalySpec, ForecastSpec, OutlierSpec, parse_monitor
from k8s_incident_agent.detection.smart.models import DataStatus, EvaluationContext, EvaluationResult, Sample, Series, SeriesKey

_FIXTURES_DIR = Path(__file__).parent / "fixtures"


def monitor(kind: str, **overrides: object) -> AnomalySpec | ForecastSpec | OutlierSpec:
    """Load the valid named fixture YAML for ``kind``, then apply overrides."""

    body = yaml.safe_load((_FIXTURES_DIR / f"{kind}.yaml").read_text(encoding="utf-8"))
    return parse_monitor({**body, **overrides})


def series(
    values,
    *,
    start: float = 0.0,
    step: float = 60.0,
    source: str = "vietops-local",
    segment: str = "simulator",
    entity: str = "CAM-01",
    model: str = "test-camera",
    metric: str = "bitrate",
    unit: str = "kbps",
    observed_at: float | None = None,
) -> Series:
    key = SeriesKey(source, segment, "test", "its-traffic-network", metric, entity, ())
    points = tuple(Sample(start + i * step, float(v)) for i, v in enumerate(values))
    return Series(
        key,
        points,
        unit,
        observed_at if observed_at is not None else points[-1].timestamp,
        {
            "site": "pilot",
            "device_type": "camera",
            "model": model,
            "probe_semantics": "rtsp_options_response",
        },
    )


def context(at: float, maintenance=()) -> EvaluationContext:
    return EvaluationContext(at, at - 300.0, tuple(maintenance))


def ready_result(at: float, anomalous: bool | None, *, status: DataStatus = DataStatus.READY) -> EvaluationResult:
    return EvaluationResult(
        series([4000], start=at).key,
        "camera-bitrate",
        "1",
        "test-v1",
        at,
        status,
        anomalous,
        "fixture",
        {},
    )
