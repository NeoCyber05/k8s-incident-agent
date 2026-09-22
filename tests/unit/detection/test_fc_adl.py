"""Unit tests for FC-ADL anomaly detection and localization."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from aiops_its.detection.fc_adl import (
    compute_affinity_matrix,
    detect_fcadl,
    localize_root_causes,
    rolling_window,
    weightedcorrs,
    win_shape,
)
from aiops_its.detection.schemas import FCADLConfig
from aiops_its.detection.service import FCADLDetector


def test_win_shape():
    """Test window weight generation for square and tapered shapes."""
    w_sq = win_shape(10, "square")
    assert w_sq.shape == (10, 1)
    assert np.allclose(w_sq, 0.1)

    w_tap = win_shape(10, "tapered")
    assert w_tap.shape == (10, 1)
    # Tapered weights should be strictly increasing towards the latest sample
    assert np.all(np.diff(w_tap.flatten()) > 0)

    with pytest.raises(ValueError, match="Unknown window shape"):
        win_shape(10, "invalid_shape")


def test_weightedcorrs():
    """Test weighted Pearson correlation calculation."""
    np.random.seed(42)
    X = np.random.randn(100, 3)
    w = win_shape(100, "tapered")
    R = weightedcorrs(X, w)

    assert R.shape == (3, 3)
    assert np.allclose(np.diag(R), 1.0)
    assert np.allclose(R, R.T)  # Symmetric
    assert np.all(R >= -1.0) and np.all(R <= 1.0)


def test_compute_affinity_matrix():
    """Test resolvent affinity matrix via sparse LU factorization."""
    # Adjacency matrix of 3 nodes
    A = np.array([
        [1.0, 0.8, 0.2],
        [0.8, 1.0, 0.5],
        [0.2, 0.5, 1.0],
    ])
    eps = 0.01
    S = compute_affinity_matrix(A, eps=eps)

    assert S.shape == (3, 3)
    # S should be positive and roughly close to I when eps is small
    assert np.all(S > 0)
    assert np.allclose(S, np.eye(3), atol=0.1)


def test_detect_fcadl_normal_series():
    """Normal multivariate series without structural shift should not trigger changepoint."""
    np.random.seed(42)
    n_samples = 200
    # 4 microservices with stationary Gaussian noise
    data = np.random.normal(loc=10.0, scale=0.5, size=(n_samples, 4))
    df = pd.DataFrame(data, columns=["auth", "cart", "payment", "frontend"])

    anomaly_seq, changepoint, labels, r_dict, exec_time = detect_fcadl(
        df, win=50, step=2, thr=0.1
    )

    assert exec_time > 0
    # No structural changepoint between distinct non-outlier clusters
    assert changepoint is None
    assert all(flag == 0 for flag in anomaly_seq)


def test_detect_fcadl_injected_anomaly():
    """Injected structural correlation and workload shift should trigger changepoint."""
    np.random.seed(42)
    n = 600
    # Segment 1 (normal baseline): stationary random noise
    s1 = np.random.normal(10.0, 1.0, (n, 3))
    # Segment 2 (anomalous): coupled load ramp and tight correlation between s2[0] and s2[1]
    s2 = np.random.normal(10.0, 1.0, (n, 3))
    s2[:, 0] += np.linspace(0, 50, n)
    s2[:, 1] = s2[:, 0] * 1.5 + np.random.normal(0, 0.5, n)

    full_data = np.vstack([s1, s2])
    df = pd.DataFrame(full_data, columns=["service_a", "service_b", "service_c"])

    anomaly_seq, changepoint, labels, r_dict, exec_time = detect_fcadl(
        df, win=100, step=5, thr=0.1
    )

    # Anomaly changepoint must be detected
    assert changepoint is not None
    # Changepoint should be around index 100 (where the second segment starts in window coordinates)
    assert 90 <= changepoint <= 110
    assert 1 in anomaly_seq


def test_localize_root_causes():
    """Test differential random walk root cause localization."""
    np.random.seed(42)
    # Simulate correlation matrices before and after fault
    r_dict = {}
    for w in range(10):
        # Normal: low correlation
        mat = np.eye(3) + np.random.uniform(0, 0.1, (3, 3))
        mat = 0.5 * (mat + mat.T)
        np.fill_diagonal(mat, 1.0)
        r_dict[w] = mat

    for w in range(10, 20):
        # Abnormal: high correlation specifically involving node 0 ("geo-db")
        mat = np.eye(3)
        mat[0, 1] = mat[1, 0] = 0.9
        mat[0, 2] = mat[2, 0] = 0.85
        r_dict[w] = mat

    labels = [0] * 10 + [1] * 10
    var_map = {0: "geo-db", 1: "geo-service", 2: "frontend"}

    ranked = localize_root_causes(r_dict, labels, changepoint=10, var_map=var_map, top_k=2)

    assert len(ranked) > 0
    # geo-db (node 0) has highest anomalous connectivity shift
    assert "geo-db" in ranked


def test_detector_service_prometheus_metrics():
    """Test FCADLDetector parsing Prometheus range query results."""
    detector = FCADLDetector(default_config=FCADLConfig(window_size=30, step=1, min_samples=2, min_cluster_size=3))

    # Synthetic Prometheus query_range output
    timestamps = [1000 + i * 15 for i in range(100)]
    np.random.seed(42)
    prom_data = [
        {
            "metric": {"service": "hotel-geo"},
            "values": [[ts, str(float(np.random.randn() + 10))] for ts in timestamps],
        },
        {
            "metric": {"service": "hotel-profile"},
            "values": [[ts, str(float(np.random.randn() + 5))] for ts in timestamps],
        },
    ]

    result = detector.detect_prometheus_metrics(prom_data)

    assert isinstance(result.has_anomaly, bool)
    assert result.total_windows > 0
    assert result.execution_time_seconds > 0
    assert result.metadata["variables"] == ["hotel-geo", "hotel-profile"]


def test_detector_service_empty_input():
    """Test detector gracefully handles insufficient data."""
    detector = FCADLDetector()

    # Empty df
    res_empty = detector.detect_dataframe(pd.DataFrame())
    assert not res_empty.has_anomaly
    assert res_empty.total_windows == 0

    # 1 variable (requires at least 2)
    res_single = detector.detect_dataframe(pd.DataFrame({"a": [1, 2, 3]}))
    assert not res_single.has_anomaly


def test_fcadl_benchmark_decision():
    """Test fcadl_decision integration in benchmark runner."""
    from aiops_its.agent.benchmark.runner import fcadl_decision
    from aiops_its.agent.benchmark.protocol import BenchmarkAction
    import json

    # Step 0: Should request metrics if available
    state_step0 = {
        "task_family": "detection",
        "step": 0,
        "available_actions": {"get_metrics": {}, "submit": {}},
        "namespace": "test-hotel-reservation",
    }
    action = fcadl_decision("", state_step0)
    assert isinstance(action, BenchmarkAction)
    assert action.name == "get_metrics"
    assert action.args == ("test-hotel-reservation",)

    # Step 1 with metrics: Should run FCADL and submit decision
    state_step1 = {
        "task_family": "detection",
        "step": 1,
        "available_actions": {"submit": {}},
        "namespace": "test-hotel-reservation",
    }
    sample_obs = json.dumps({
        "service_a": [1.0, 1.1, 1.0, 1.2, 1.0] * 10,
        "service_b": [2.0, 2.1, 2.0, 2.2, 2.0] * 10,
    })
    decision_str = fcadl_decision(sample_obs, state_step1)
    assert "submit(" in decision_str


def test_prometheus_matrix_keeps_two_metrics_for_one_service() -> None:
    def _series(service: str, metric_name: str, values: list[float]) -> dict[str, Any]:
        return {
            "metric": {"service": service, "__name__": metric_name},
            "values": [[float(i * 15), str(val)] for i, val in enumerate(values)],
        }

    config = FCADLConfig(window_size=2, step=1, min_samples=2, min_cluster_size=1)
    result = FCADLDetector(default_config=config).detect_prometheus_metrics([
        _series("checkout", "latency", [1.0, 2.0, 3.0, 4.0, 5.0]),
        _series("checkout", "errors", [0.0, 0.0, 1.0, 1.0, 2.0]),
    ])
    assert len(result.metadata["variables"]) == 2
    assert len(set(result.metadata["variables"])) == 2

