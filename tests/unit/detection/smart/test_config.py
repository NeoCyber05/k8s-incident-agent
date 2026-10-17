"""Tests for validated monitor config (Task 1)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
import yaml

from aiops_its.detection.smart.config import (
    AnomalySpec,
    ForecastSpec,
    OutlierSpec,
    load_monitors,
    parse_monitor,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load_fixture(kind: str) -> dict:
    return yaml.safe_load((FIXTURES / f"{kind}.yaml").read_text(encoding="utf-8"))


# --- happy path: fixtures parse into the right discriminated type -------


def test_anomaly_fixture_parses_as_anomaly_spec():
    spec = parse_monitor(_load_fixture("anomaly"))
    assert isinstance(spec, AnomalySpec)
    assert spec.kind == "anomaly"
    assert spec.algorithm == "seasonal_robust"
    assert spec.monitor_id == "camera-bitrate"
    assert spec.source_id == "vietops-local"
    assert spec.segment == "simulator"


def test_forecast_fixture_parses_as_forecast_spec():
    spec = parse_monitor(_load_fixture("forecast"))
    assert isinstance(spec, ForecastSpec)
    assert spec.kind == "forecast"
    assert spec.algorithm == "robust_linear"
    assert spec.limit == 65.0


def test_outlier_fixture_parses_as_outlier_spec():
    spec = parse_monitor(_load_fixture("outlier"))
    assert isinstance(spec, OutlierSpec)
    assert spec.kind == "outlier"
    assert spec.algorithm == "peer_mad"
    assert spec.min_peers >= 4


# --- shadow default -------------------------------------------------------


def test_shadow_is_the_default_mode():
    body = _load_fixture("anomaly")
    assert "mode" not in body, "fixture must omit mode to exercise the default"
    spec = parse_monitor(body)
    assert spec.mode == "shadow"


# --- config_version hashing -----------------------------------------------


def test_config_version_is_deterministic_and_excludes_itself():
    body = _load_fixture("anomaly")
    spec_a = parse_monitor(body)
    spec_b = parse_monitor(body)
    assert spec_a.config_version == spec_b.config_version
    assert spec_a.config_version != ""

    changed = parse_monitor({**body, "sensitivity": body["sensitivity"] + 1})
    assert changed.config_version != spec_a.config_version


# --- invalid algorithm-kind combinations -----------------------------------


@pytest.mark.parametrize(
    "kind,bad_algorithm",
    [
        ("anomaly", "robust_linear"),
        ("anomaly", "peer_mad"),
        ("forecast", "seasonal_robust"),
        ("forecast", "peer_mad"),
        ("outlier", "rolling_basic"),
        ("outlier", "robust_linear"),
    ],
)
def test_invalid_algorithm_kind_combination_rejected(kind, bad_algorithm):
    body = {**_load_fixture(kind), "algorithm": bad_algorithm}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_unknown_algorithm_rejected_not_coerced():
    body = {**_load_fixture("anomaly"), "algorithm": "sarima"}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_malformed_forecast_cannot_become_anomaly():
    """A broken forecast config must fail, not silently parse as anomaly."""

    body = _load_fixture("forecast")
    body["kind"] = "anomaly"  # masquerade as anomaly without anomaly fields
    with pytest.raises(ValueError):
        parse_monitor(body)


# --- NaN / non-positive floors ---------------------------------------------


@pytest.mark.parametrize("bad_value", [0, -1, float("nan"), float("inf"), float("-inf")])
def test_resolution_floor_must_be_positive_finite(bad_value):
    body = {**_load_fixture("anomaly"), "resolution_floor": bad_value}
    with pytest.raises(ValueError):
        parse_monitor(body)


@pytest.mark.parametrize("bad_value", [0, -1, float("nan")])
def test_anomaly_sensitivity_must_be_positive_finite(bad_value):
    body = {**_load_fixture("anomaly"), "sensitivity": bad_value}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_forecast_limit_nan_rejected():
    body = {**_load_fixture("forecast"), "limit": float("nan")}
    with pytest.raises(ValueError):
        parse_monitor(body)


# --- invalid horizon/window -------------------------------------------------


@pytest.mark.parametrize("bad_value", [0, -100])
def test_forecast_horizon_must_be_positive(bad_value):
    body = {**_load_fixture("forecast"), "horizon_seconds": bad_value}
    with pytest.raises(ValueError):
        parse_monitor(body)


@pytest.mark.parametrize("bad_value", [0, -100])
def test_forecast_fit_window_must_be_positive(bad_value):
    body = {**_load_fixture("forecast"), "fit_window_seconds": bad_value}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_forecast_horizon_cannot_wildly_exceed_fit_window():
    body = {**_load_fixture("forecast"), "fit_window_seconds": 60, "horizon_seconds": 10_000}
    with pytest.raises(ValueError):
        parse_monitor(body)


# --- missing limit / volume identity ----------------------------------------


def test_forecast_requires_limit_and_volume_identity():
    body = yaml.safe_load((Path(__file__).parent / "fixtures" / "forecast.yaml").read_text())
    body.update({"metric_family": "storage", "limit": None, "volume_labels": []})
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_disabled_storage_forecast_allows_missing_limit_with_activation_reason():
    body = _load_fixture("forecast")
    body.update(
        {
            "enabled": False,
            "metric_family": "storage",
            "limit": None,
            "volume_labels": [],
            "activation_reason": "missing_storage_telemetry",
        }
    )
    spec = parse_monitor(body)
    assert spec.enabled is False
    assert spec.activation_reason == "missing_storage_telemetry"


def test_disabled_forecast_without_activation_reason_rejected():
    body = {**_load_fixture("forecast"), "enabled": False}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_outlier_requires_nonempty_group_fields():
    body = {**_load_fixture("outlier"), "group_fields": []}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_outlier_rejects_tcp_connect_as_probe_semantics():
    body = {**_load_fixture("outlier"), "probe_semantics": "tcp_connect"}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_outlier_min_peers_floor():
    body = {**_load_fixture("outlier"), "min_peers": 1}
    with pytest.raises(ValueError):
        parse_monitor(body)


# --- duplicate monitor IDs ---------------------------------------------------


def test_load_monitors_rejects_duplicate_ids(tmp_path):
    body = _load_fixture("anomaly")
    doc = {"monitors": [body, {**body}]}
    path = tmp_path / "monitors.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        load_monitors(path)


def test_load_monitors_returns_tuple_of_specs(tmp_path):
    doc = {"monitors": [_load_fixture("anomaly"), _load_fixture("forecast"), _load_fixture("outlier")]}
    path = tmp_path / "monitors.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    specs = load_monitors(path)
    assert len(specs) == 3
    assert {s.kind for s in specs} == {"anomaly", "forecast", "outlier"}


# --- weekly retention contract ----------------------------------------------


def test_weekly_seasonal_requires_three_full_cycles():
    body = {**_load_fixture("anomaly"), "seasonality": "weekly", "retention_days": 14}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_weekly_seasonal_accepts_21_days_minimum():
    body = {**_load_fixture("anomaly"), "seasonality": "weekly", "retention_days": 21}
    spec = parse_monitor(body)
    assert spec.retention_days == 21


def test_daily_seasonal_requires_three_days_minimum():
    body = {**_load_fixture("anomaly"), "seasonality": "daily", "retention_days": 2}
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_seasonal_robust_requires_seasonality():
    body = {**_load_fixture("anomaly")}
    body.pop("seasonality", None)
    body["algorithm"] = "seasonal_robust"
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_rolling_basic_requires_window_not_seasonality():
    body = {
        **_load_fixture("anomaly"),
        "algorithm": "rolling_basic",
        "seasonality": None,
        "retention_days": None,
        "rolling_window_evaluations": 180,
    }
    spec = parse_monitor(body)
    assert spec.algorithm == "rolling_basic"
    assert spec.seasonality is None


def test_rolling_basic_rejects_seasonality():
    body = {
        **_load_fixture("anomaly"),
        "algorithm": "rolling_basic",
        "rolling_window_evaluations": 180,
    }
    with pytest.raises(ValueError):
        parse_monitor(body)


def test_rolling_basic_requires_window_evaluations():
    body = {
        **_load_fixture("anomaly"),
        "algorithm": "rolling_basic",
        "seasonality": None,
        "retention_days": None,
    }
    with pytest.raises(ValueError):
        parse_monitor(body)


# --- min_coverage_ratio global floor -----------------------------------------


def test_min_coverage_ratio_below_80pct_rejected():
    body = {**_load_fixture("anomaly"), "min_coverage_ratio": 0.5}
    with pytest.raises(ValueError):
        parse_monitor(body)


# --- repo config file loads cleanly ------------------------------------------


def test_repo_its_smart_monitors_config_loads():
    repo_root = Path(__file__).resolve().parents[4]
    config_path = repo_root / "config" / "its_smart_monitors.yaml"
    specs = load_monitors(config_path)
    assert len(specs) >= 3
    by_id = {s.monitor_id: s for s in specs}

    storage = next(s for s in specs if isinstance(s, ForecastSpec) and s.metric_family == "storage")
    assert storage.enabled is False
    assert storage.activation_reason == "missing_storage_telemetry"

    thermal = next(s for s in specs if s.monitor_id == "cabinet-thermal-forecast")
    assert thermal.mode == "alert"
    shadow_monitors = [s for s in specs if s.monitor_id not in {storage.monitor_id, thermal.monitor_id}]
    assert shadow_monitors, "expected at least one non-storage monitor"
    assert all(s.mode == "shadow" for s in shadow_monitors)
    assert all(s.enabled for s in shadow_monitors)


def test_repo_aiopslab_smart_monitors_config_loads():
    repo_root = Path(__file__).resolve().parents[4]
    config_path = repo_root / "config" / "aiopslab_smart_monitors.yaml"
    specs = load_monitors(config_path)
    assert len(specs) == 3
    kinds = {s.kind for s in specs}
    assert kinds == {"anomaly", "forecast", "outlier"}

    memory_forecast = next(s for s in specs if isinstance(s, ForecastSpec))
    assert memory_forecast.metric_family == "memory"
    assert memory_forecast.limit == 1073741824.0

