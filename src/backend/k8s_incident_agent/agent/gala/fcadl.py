"""FC-ADL localization adapter and deterministic random walk with restart (RWR)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any

import numpy as np
import pandas as pd

from k8s_incident_agent.detection.fc_adl import compute_affinity_matrix, rolling_window, weightedcorrs, win_shape
from .config import GalaConfig
from .models import (
    DependencyGraph,
    EdgeObservation,
    IncidentSnapshot,
    MetricSeries,
    ModalityRanking,
    ModalityScore,
    ServiceKey,
)


class ProbabilityMassError(RuntimeError):
    """Raised when RWR probability mass conservation invariant is violated."""


@dataclass(frozen=True)
class RwrResult:
    """Result of random walk with restart."""

    probabilities: np.ndarray
    converged: bool
    iterations: int
    mass_error: float = 0.0


def series_column_key(labels: Mapping[str, Any], service_label_key: str = "service") -> str:
    """Create a unique, deterministic column key for a metric series."""
    svc = str(labels.get(service_label_key) or labels.get("app") or labels.get("pod") or "unknown_service")
    metric = str(labels.get("__name__") or "")
    extra = {
        str(k): str(v)
        for k, v in sorted(labels.items(), key=lambda pair: str(pair[0]))
        if str(k) not in (service_label_key, "app", "pod", "__name__", "instance")
    }
    parts = [svc]
    if metric:
        parts.append(metric)
    if extra:
        parts.append(",".join(f"{k}={v}" for k, v in extra.items()))
    return ":".join(parts)


def random_walk_with_restart(
    weights: np.ndarray,
    p0: np.ndarray,
    *,
    alpha: float = 0.15,
    tolerance: float = 1e-8,
    max_iterations: int = 100,
    mass_tolerance: float = 1e-12,
) -> RwrResult:
    """Deterministic mass-preserving Random Walk with Restart.

    Redistributes dangling mass back into personalization vector p0 on each step,
    strictly asserting mass conservation sum(p) == 1.0 within mass_tolerance.
    """
    if weights.ndim != 2 or weights.shape[0] != weights.shape[1]:
        raise ValueError("weights must be a square 2D matrix")
    n = weights.shape[0]
    if p0.shape != (n,):
        raise ValueError(f"p0 shape {p0.shape} does not match matrix dimension {n}")

    p0_sum = float(p0.sum())
    if abs(p0_sum - 1.0) > mass_tolerance:
        raise ProbabilityMassError(f"Initial personalization vector p0 must sum to 1.0 (got {p0_sum})")

    # Row-normalize weights into transition matrix P
    row_sums = weights.sum(axis=1)
    dangling = (row_sums == 0)
    transition = np.zeros_like(weights, dtype=float)
    non_dangling = ~dangling
    if np.any(non_dangling):
        transition[non_dangling] = weights[non_dangling] / row_sums[non_dangling, np.newaxis]

    p = p0.copy().astype(float)
    mass_err = 0.0

    for iteration in range(max_iterations):
        dangling_mass = float(p[dangling].sum())
        next_p = alpha * p0 + (1.0 - alpha) * (transition.T @ p + dangling_mass * p0)
        mass_err = abs(float(next_p.sum()) - 1.0)
        if mass_err > mass_tolerance:
            raise ProbabilityMassError(f"RWR probability mass was not conserved (error={mass_err})")

        if np.linalg.norm(next_p - p, ord=1) <= tolerance:
            return RwrResult(next_p, True, iteration + 1, mass_err)
        p = next_p

    return RwrResult(p, False, max_iterations, mass_err)


@dataclass(frozen=True)
class DeltaGraph:
    """Differential graph computed from normal and abnormal affinity matrices."""

    delta_g: np.ndarray
    transition_matrix: np.ndarray
    column_keys: tuple[str, ...]
    edge_types: Mapping[tuple[str, str], str] = field(default_factory=dict)


def build_delta_graph(
    a_normal: np.ndarray,
    a_abnormal: np.ndarray,
    column_keys: Sequence[str],
    *,
    dependency_graph: DependencyGraph | None = None,
    col_to_service: Mapping[str, ServiceKey] | None = None,
    registry_penalty: float = 0.5,
) -> DeltaGraph:
    """Build positive DeltaG and orient edges along fresh runtime/registry dependencies."""
    delta_g = a_abnormal - a_normal
    np.fill_diagonal(delta_g, 0.0)
    w = np.maximum(0.0, delta_g)

    col_tuple = tuple(column_keys)
    n = len(col_tuple)
    col_map = col_to_service or {}
    edge_types: dict[tuple[str, str], str] = {}

    # Build lookup of directed dependency edges between services
    runtime_deps: set[tuple[ServiceKey, ServiceKey]] = set()
    registry_deps: set[tuple[ServiceKey, ServiceKey]] = set()
    if dependency_graph is not None:
        for edge in dependency_graph.edges:
            if edge.source in ("istio", "tempo"):
                runtime_deps.add((edge.caller, edge.callee))
            elif edge.source == "registry":
                registry_deps.add((edge.caller, edge.callee))

    transition_w = w.copy()

    for i in range(n):
        for j in range(i + 1, n):
            col_i, col_j = col_tuple[i], col_tuple[j]
            svc_i = col_map.get(col_i)
            svc_j = col_map.get(col_j)

            if svc_i is None or svc_j is None or svc_i == svc_j:
                # Within same service or unknown: retain symmetric
                edge_types[(col_i, col_j)] = "internal"
                edge_types[(col_j, col_i)] = "internal"
                continue

            has_fwd_runtime = (svc_i, svc_j) in runtime_deps
            has_rev_runtime = (svc_j, svc_i) in runtime_deps
            has_fwd_registry = (svc_i, svc_j) in registry_deps
            has_rev_registry = (svc_j, svc_i) in registry_deps

            if has_fwd_runtime and not has_rev_runtime:
                # Orient i -> j (caller -> callee)
                transition_w[i, j] = max(w[i, j], w[j, i])
                transition_w[j, i] = 0.0
                edge_types[(col_i, col_j)] = "runtime"
            elif has_rev_runtime and not has_fwd_runtime:
                # Orient j -> i (caller -> callee)
                transition_w[j, i] = max(w[i, j], w[j, i])
                transition_w[i, j] = 0.0
                edge_types[(col_j, col_i)] = "runtime"
            elif has_fwd_registry and not has_rev_registry:
                # Orient i -> j with registry penalty
                transition_w[i, j] = max(w[i, j], w[j, i]) * registry_penalty
                transition_w[j, i] = 0.0
                edge_types[(col_i, col_j)] = "registry"
            elif has_rev_registry and not has_fwd_registry:
                # Orient j -> i with registry penalty
                transition_w[j, i] = max(w[i, j], w[j, i]) * registry_penalty
                transition_w[i, j] = 0.0
                edge_types[(col_j, col_i)] = "registry"
            else:
                # Bidirectional non-causal localization
                edge_types[(col_i, col_j)] = "unoriented"
                edge_types[(col_j, col_i)] = "unoriented"

    return DeltaGraph(
        delta_g=delta_g,
        transition_matrix=transition_w,
        column_keys=col_tuple,
        edge_types=edge_types,
    )


class FcAdlLocalizer:
    """FC-ADL metric localizer combining correlation change and deterministic RWR."""

    def __init__(self, config: GalaConfig | None = None) -> None:
        self.config = config or GalaConfig()

    def localize(
        self,
        snapshot: IncidentSnapshot,
        dependency_graph: DependencyGraph,
    ) -> ModalityRanking:
        """Compute grounded service ranking via FC-ADL and deterministic RWR."""
        if not snapshot.metrics:
            return ModalityRanking(
                modality="fcadl",
                status="insufficient_data",
                items=(),
                reason="no metric series present in snapshot",
            )

        # Build DataFrame of aligned series
        series_records: dict[str, dict[float, float]] = {}
        col_to_service: dict[str, ServiceKey] = {}
        col_to_evidence: dict[str, list[str]] = {}

        for s in snapshot.metrics:
            col_id = series_column_key(dict(s.labels))
            if col_id not in series_records:
                series_records[col_id] = {}
                col_to_service[col_id] = s.service
                col_to_evidence[col_id] = []
            if s.evidence_id:
                col_to_evidence[col_id].append(s.evidence_id)
            for pt in s.points:
                series_records[col_id][pt.timestamp.timestamp()] = pt.value

        if len(series_records) < 2:
            return ModalityRanking(
                modality="fcadl",
                status="insufficient_data",
                items=(),
                reason="fewer than 2 metric series available for correlation",
            )

        raw_df = pd.DataFrame.from_dict(series_records).sort_index()
        max_null_ratio = getattr(self.config, "max_null_ratio", 0.2)
        null_ratios = raw_df.isna().mean()
        valid_columns = [col for col in raw_df.columns if null_ratios[col] <= max_null_ratio]

        if len(valid_columns) < 2:
            return ModalityRanking(
                modality="fcadl",
                status="insufficient_data",
                items=(),
                reason=f"fewer than 2 valid metric series with null ratio <= {max_null_ratio}",
            )

        df = raw_df[valid_columns].ffill().bfill()
        if df.isna().any().any():
            df = df.dropna()

        columns = list(df.columns)
        n = len(columns)

        if len(columns) < 2 or len(df) < 6:
            return ModalityRanking(
                modality="fcadl",
                status="insufficient_data",
                items=(),
                reason="insufficient samples or series after filtering missing values",
            )

        # Determine normal and abnormal windows based on snapshot.tau
        if snapshot.tau is not None:
            tau_ts = (
                snapshot.tau.timestamp()
                if snapshot.tau.tzinfo is not None
                else snapshot.tau.replace(tzinfo=timezone.utc).timestamp()
            )
        else:
            mid = len(df) // 2
            tau_ts = float(df.index[mid])

        df_normal = df[df.index < tau_ts]
        df_abnormal = df[df.index >= tau_ts]

        if len(df_normal) < 3 or len(df_abnormal) < 3:
            return ModalityRanking(
                modality="fcadl",
                status="insufficient_data",
                items=(),
                reason=(
                    f"insufficient samples in normal ({len(df_normal)}) or "
                    f"abnormal ({len(df_abnormal)}) window around tau (require >= 3 each)"
                ),
            )

        w_norm = win_shape(len(df_normal), "square")
        w_abnorm = win_shape(len(df_abnormal), "tapered")

        r_normal = weightedcorrs(df_normal.values, w_norm)
        r_abnormal = weightedcorrs(df_abnormal.values, w_abnorm)

        # Compute resolvent affinity matrices
        a_normal = compute_affinity_matrix(r_normal, eps=0.01)
        a_abnormal = compute_affinity_matrix(r_abnormal, eps=0.01)

        # Build oriented DeltaGraph
        delta_graph = build_delta_graph(
            a_normal=a_normal,
            a_abnormal=a_abnormal,
            column_keys=columns,
            dependency_graph=dependency_graph,
            col_to_service=col_to_service,
        )

        # Personalization vector p0 from anomaly variance / shift
        vars_diff = np.abs(df_abnormal.values.std(axis=0) - df_normal.values.std(axis=0))
        if self.config.fcadl_level_shift:
            vars_diff = vars_diff + np.abs(df_abnormal.values.mean(axis=0) - df_normal.values.mean(axis=0))
        if np.sum(vars_diff) > 1e-12:
            p0 = vars_diff / np.sum(vars_diff)
        else:
            p0 = np.full(n, 1.0 / n)

        # Run RWR
        rwr_res = random_walk_with_restart(
            delta_graph.transition_matrix,
            p0,
            alpha=self.config.rwr_alpha,
            tolerance=self.config.rwr_tolerance,
            max_iterations=self.config.rwr_max_iterations,
            mass_tolerance=self.config.rwr_mass_tolerance,
        )

        # Map series probabilities to service level
        # Aggregate each service by the mean of its highest three valid series scores
        service_series_scores: dict[ServiceKey, list[float]] = {}
        service_evidence: dict[ServiceKey, set[str]] = {}

        for idx, col in enumerate(columns):
            svc = col_to_service[col]
            if svc not in service_series_scores:
                service_series_scores[svc] = []
                service_evidence[svc] = set()
            service_series_scores[svc].append(float(rwr_res.probabilities[idx]))
            service_evidence[svc].update(col_to_evidence.get(col, []))

        service_final_scores: list[tuple[float, ServiceKey, tuple[str, ...]]] = []
        for svc, scores in service_series_scores.items():
            top3 = sorted(scores, reverse=True)[:3]
            mean_score = float(np.mean(top3)) if top3 else 0.0
            service_final_scores.append((mean_score, svc, tuple(sorted(service_evidence[svc]))))

        # Sort descending by score, then ascending by canonical ServiceKey
        service_final_scores.sort(key=lambda item: (-item[0], item[1]))

        items: list[ModalityScore] = []
        for rank, (score, svc, ev_ids) in enumerate(service_final_scores, start=1):
            items.append(
                ModalityScore(
                    service=svc,
                    score=round(score, 8),
                    rank=rank,
                    evidence_ids=ev_ids,
                    features={
                        "mean_top3_score": round(score, 8),
                        "series_count": float(len(service_series_scores[svc])),
                    },
                )
            )

        return ModalityRanking(
            modality="fcadl",
            status="ok",
            items=tuple(items),
            metadata={
                "rwr_iterations": rwr_res.iterations,
                "rwr_converged": rwr_res.converged,
                "rwr_mass_error": rwr_res.mass_error,
                "total_series": n,
            },
        )


__all__ = [
    "DeltaGraph",
    "FcAdlLocalizer",
    "ProbabilityMassError",
    "RwrResult",
    "build_delta_graph",
    "random_walk_with_restart",
    "series_column_key",
]
