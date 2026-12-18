"""Unit tests for BaroAdapter."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

import pytest

from k8s_incident_agent.agent.gala.baro import BaroAdapter
from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import (
    IncidentSnapshot,
    MetricPoint,
    MetricSeries,
    ServiceKey,
)


def _raise(exc: Exception) -> Callable[..., Any]:
    def _inner(*args: Any, **kwargs: Any) -> Any:
        raise exc

    return _inner


def _snapshot() -> IncidentSnapshot:
    svc_geo = ServiceKey("hotel", "benchmark", "default", "geo")
    svc_frontend = ServiceKey("hotel", "benchmark", "default", "frontend")

    points1 = tuple(
        MetricPoint(timestamp=datetime.fromtimestamp(1_700_000_000 + i * 15, tz=timezone.utc), value=10.0 + i)
        for i in range(10)
    )
    points2 = tuple(
        MetricPoint(timestamp=datetime.fromtimestamp(1_700_000_000 + i * 15, tz=timezone.utc), value=5.0 + i * 0.5)
        for i in range(10)
    )

    series = (
        MetricSeries(
            series_id="geo:latency",
            service=svc_geo,
            metric_name="latency",
            labels=(("service", "geo"), ("__name__", "latency")),
            points=points1,
            evidence_id="ev-geo-1",
        ),
        MetricSeries(
            series_id="frontend:latency",
            service=svc_frontend,
            metric_name="latency",
            labels=(("service", "frontend"), ("__name__", "latency")),
            points=points2,
            evidence_id="ev-frontend-1",
        ),
    )

    return IncidentSnapshot(
        snapshot_id="snap-baro-1",
        alert_id="alert-1",
        target_id="hotel",
        environment="benchmark",
        namespace="default",
        window_start=datetime.fromtimestamp(1_700_000_000, tz=timezone.utc),
        window_end=datetime.fromtimestamp(1_700_000_150, tz=timezone.utc),
        tau=None,
        metrics=series,
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=("ev-geo-1", "ev-frontend-1"),
        unavailable_sources=(),
    )


def test_baro_uses_fcadl_tau_for_robust_scores(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_score(metrics: Any, inject_time: Any = None, **kwargs: Any) -> dict[str, Any]:
        seen["tau"] = inject_time
        assert "time" in metrics.columns
        return {
            "ranks": ["geo:latency", "frontend:latency"],
            "scores": [("geo:latency", 9.0), ("frontend:latency", 3.0)],
        }

    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.robust_scorer", fake_score)
    ranking = BaroAdapter().rank(_snapshot(), fcadl_tau=1_700_000_000)

    assert seen["tau"] == 1_700_000_000
    assert ranking.status == "ok"
    assert len(ranking.items) == 2
    assert ranking.items[0].service.service_name == "geo"
    assert ranking.items[0].score == 9.0
    assert ranking.items[1].service.service_name == "frontend"
    assert ranking.items[1].score == 3.0


def test_baro_uses_window_midpoint_when_changepoint_is_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.bocpd", lambda data: [])

    def fake_score(metrics: Any, inject_time: Any = None, **kwargs: Any) -> dict[str, Any]:
        seen["tau"] = inject_time
        assert "time" in metrics.columns
        return {"ranks": ["geo:latency"]}

    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.robust_scorer", fake_score)
    ranking = BaroAdapter().rank(_snapshot())
    assert ranking.status == "ok"
    assert seen["tau"] is not None


def test_baro_replaces_endpoint_changepoint_with_midpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.bocpd", lambda data: [1_700_000_000])

    def fake_score(metrics: Any, inject_time: Any = None, **kwargs: Any) -> dict[str, Any]:
        seen["tau"] = inject_time
        return {"ranks": ["geo:latency"]}

    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.robust_scorer", fake_score)
    ranking = BaroAdapter().rank(_snapshot())
    assert ranking.status == "ok"
    assert seen["tau"] > 1_700_000_000


def test_baro_failure_is_data_not_an_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.robust_scorer", _raise(RuntimeError("boom")))
    ranking = BaroAdapter().rank(_snapshot(), fcadl_tau=10)

    assert ranking.status == "failed"
    assert ranking.modality == "baro"
    assert "boom" in (ranking.reason or "")
    assert len(ranking.items) == 0


def test_baro_uses_bocpd_when_fcadl_tau_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_bocpd(data: Any) -> list[int]:
        seen["bocpd_called"] = True
        return [1_700_000_060]

    def fake_score(metrics: Any, inject_time: Any = None, **kwargs: Any) -> dict[str, Any]:
        seen["tau"] = inject_time
        return {
            "ranks": ["geo:latency"],
            "scores": [("geo:latency", 5.0)],
        }

    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.bocpd", fake_bocpd)
    monkeypatch.setattr("k8s_incident_agent.agent.gala.baro.robust_scorer", fake_score)

    ranking = BaroAdapter().rank(_snapshot(), fcadl_tau=None)

    assert seen.get("bocpd_called") is True
    assert seen.get("tau") == 1_700_000_060
    assert ranking.status == "ok"
    assert ranking.metadata.get("tau") == 1_700_000_060
    assert ranking.metadata.get("tau_source") == "baro"


def test_baro_returns_insufficient_data_when_no_metrics() -> None:
    empty_snap = IncidentSnapshot(
        snapshot_id="snap-empty",
        alert_id="alert-1",
        target_id="hotel",
        environment="benchmark",
        namespace="default",
        window_start=datetime.fromtimestamp(1_700_000_000, tz=timezone.utc),
        window_end=datetime.fromtimestamp(1_700_000_150, tz=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    ranking = BaroAdapter().rank(empty_snap, fcadl_tau=None)

    assert ranking.status == "insufficient_data"
    assert ranking.modality == "baro"
    assert len(ranking.items) == 0
