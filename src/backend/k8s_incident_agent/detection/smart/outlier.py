"""Peer-group outlier detection via per-entity median + cross-peer MAD (Task 5).

Pure statistical algorithm only -- no Prometheus I/O, no persistence/
lifecycle state. ``evaluate_outliers`` is called once per evaluation tick,
given every candidate peer series for one ``OutlierSpec``; Task 6's
lifecycle state machine owns persistence-streak counting across ticks.

Group membership is never assumed from the caller: this module revalidates,
for every peer passed in, that it actually belongs to the same peer group as
the majority (identical value on every one of ``spec.group_fields``, same
reported unit) before letting it contribute to -- or be scored against --
the cross-peer baseline. A peer that fails this check, is stale/under-
covered for the evaluation window, or is missing a required group field
(e.g. no known camera model) is excluded from the statistic and gets back
its own result explaining why, rather than being silently dropped or pooled
with devices it cannot be meaningfully compared to (design doc section 7).

A group-wide shift (every peer trending the same way, e.g. a shared network
hop getting slow) is not flagged: the cross-peer median moves with the
group, so no single peer's score crosses the sensitivity band in that case
-- that is a shared-root-cause signal, not a single-device anomaly, and this
module deliberately does not try to detect it.
"""

from __future__ import annotations

from typing import Mapping, Sequence

import numpy as np

from k8s_incident_agent.detection.smart.config import OutlierSpec
from k8s_incident_agent.detection.smart.models import DataStatus, EvaluationContext, EvaluationResult, Series
from k8s_incident_agent.detection.smart.series import align_samples, coverage_ratio

__all__ = ["evaluate_outliers"]

# Robust-scale conversion factor (same form as Task 3's anomaly score).
_MAD_TO_SIGMA = 1.4826

# SeriesKey-resident group fields vs. metadata-resident ones (design doc
# section 4: identity lives on the key, device/inventory facts in metadata).
_KEY_FIELDS = {"source_id", "segment", "environment", "application_id", "metric", "entity_id"}


def _group_value(peer: Series, field: str) -> str | None:
    if field in _KEY_FIELDS:
        value = getattr(peer.key, field, None)
    else:
        value = peer.metadata.get(field)
    return str(value) if value else None


def _fingerprint(peer: Series, fields: Sequence[str]) -> tuple[str | None, ...]:
    return tuple(_group_value(peer, field) for field in fields)


def _window_value(
    peer: Series, evaluated_at: float, step_seconds: float, window_seconds: float
) -> tuple[float | None, float]:
    """Per-entity median over the aligned window ending at ``evaluated_at``, with its coverage ratio."""

    aligned = align_samples(peer.samples, step_seconds)
    window_start = evaluated_at - window_seconds
    window = [(ts, value) for ts, value in aligned if window_start <= ts <= evaluated_at]
    ratio = coverage_ratio(window)
    present = [value for _ts, value in window if value is not None]
    if not present:
        return None, ratio
    return float(np.median(np.asarray(present, dtype=float))), ratio


def _is_anomalous(value: float, lower: float, upper: float, direction: str) -> bool:
    if direction == "below":
        return value < lower
    if direction == "above":
        return value > upper
    return value < lower or value > upper


def _result(
    spec: OutlierSpec,
    peer: Series,
    ctx: EvaluationContext,
    model_version: str,
    data_status: DataStatus,
    anomalous: bool | None,
    reason: str,
    details: Mapping[str, object],
) -> EvaluationResult:
    return EvaluationResult(
        peer.key, spec.monitor_id, spec.config_version, model_version, ctx.evaluated_at,
        data_status, anomalous, reason, dict(details),
    )


def evaluate_outliers(
    spec: OutlierSpec, peers: Sequence[Series], ctx: EvaluationContext
) -> tuple[EvaluationResult, ...]:
    """Evaluate one peer_mad outlier monitor tick against every candidate peer.

    Returns exactly one ``EvaluationResult`` per entry in ``peers`` (input
    order is preserved). A peer is excluded from the cross-peer statistic --
    with an explicit reason recorded in its own result, never a silent drop
    -- when it does not match the majority on every one of
    ``spec.group_fields``, reports a different unit than ``spec.unit``, is
    missing a required group field (e.g. no camera model on record), or has
    insufficient coverage/freshness over ``spec.window_seconds``. If, after
    exclusion, fewer than ``spec.min_peers`` members remain, no peer in the
    group can be scored this tick.
    """

    if ctx.training_cutoff > ctx.evaluated_at:
        raise ValueError(
            f"{spec.monitor_id}: EvaluationContext.training_cutoff ({ctx.training_cutoff!r}) "
            f"must not be after evaluated_at ({ctx.evaluated_at!r})"
        )
    if not peers:
        return ()

    model_version = f"{spec.algorithm}-v1"
    step_seconds = float(spec.evaluation_interval_seconds)

    fingerprints = [_fingerprint(peer, spec.group_fields) for peer in peers]
    counts: dict[tuple[str | None, ...], int] = {}
    for fingerprint in fingerprints:
        counts[fingerprint] = counts.get(fingerprint, 0) + 1
    majority_fingerprint = max(counts, key=lambda fingerprint: counts[fingerprint])

    window_values: dict[int, tuple[float, float]] = {}
    excluded: dict[int, str] = {}

    for index, peer in enumerate(peers):
        fingerprint = fingerprints[index]
        if any(value is None for value in fingerprint):
            missing = [field for field, value in zip(spec.group_fields, fingerprint) if value is None]
            excluded[index] = f"missing group metadata: {', '.join(missing)}"
            continue
        if fingerprint != majority_fingerprint:
            excluded[index] = (
                f"group mismatch on {list(spec.group_fields)}: {fingerprint!r} != "
                f"majority {majority_fingerprint!r}"
            )
            continue
        if peer.unit != spec.unit:
            excluded[index] = f"unit mismatch: series reports {peer.unit!r}, monitor expects {spec.unit!r}"
            continue
        if peer.observed_at is None or (ctx.evaluated_at - peer.observed_at) > spec.window_seconds:
            excluded[index] = "stale observation: no fresh value within the evaluation window"
            continue
        value, ratio = _window_value(peer, ctx.evaluated_at, step_seconds, spec.window_seconds)
        if value is None:
            excluded[index] = "no observed value within the evaluation window"
            continue
        if ratio < spec.min_coverage_ratio:
            excluded[index] = f"coverage {ratio:.2f} below required {spec.min_coverage_ratio:.2f}"
            continue
        window_values[index] = (value, ratio)

    eligible_indices = sorted(window_values)
    eligible_ids = tuple(peers[index].key.entity_id for index in eligible_indices)
    results: list[EvaluationResult | None] = [None] * len(peers)

    base_exclusion_details = {
        "peer_ids": eligible_ids,
        "peer_count": len(eligible_indices),
        "peer_median": None,
        "peer_mad": None,
        "score": None,
    }

    for index, reason in excluded.items():
        results[index] = _result(
            spec, peers[index], ctx, model_version, DataStatus.ERROR, None,
            f"excluded from peer group: {reason}",
            {**base_exclusion_details, "excluded_reason": reason},
        )

    if len(eligible_indices) < spec.min_peers:
        reason = (
            f"peer group too small after exclusions: have {len(eligible_indices)} eligible peers, "
            f"need >= {spec.min_peers}"
        )
        for index in eligible_indices:
            results[index] = _result(
                spec, peers[index], ctx, model_version, DataStatus.INSUFFICIENT_DATA, None, reason,
                {**base_exclusion_details, "min_peers": spec.min_peers},
            )
        return tuple(results)

    values = np.asarray([window_values[index][0] for index in eligible_indices], dtype=float)
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    scale = max(_MAD_TO_SIGMA * mad, spec.resolution_floor)
    lower = median - spec.sensitivity * scale
    upper = median + spec.sensitivity * scale

    for index in eligible_indices:
        value, ratio = window_values[index]
        score = (value - median) / scale
        anomalous = _is_anomalous(value, lower, upper, spec.direction)
        details = {
            "peer_ids": eligible_ids,
            "peer_count": len(eligible_indices),
            "peer_median": median,
            "peer_mad": mad,
            "score": score,
            "lower": lower,
            "upper": upper,
            "scale": scale,
            "observed": value,
            "coverage_ratio": ratio,
        }
        reason = (
            f"value {value!r} is a peer-group outlier (score {score:.2f}, median {median!r}, "
            f"{len(eligible_indices)} peers)"
            if anomalous
            else f"value {value!r} within peer-group range [{lower!r}, {upper!r}]"
        )
        results[index] = _result(spec, peers[index], ctx, model_version, DataStatus.READY, anomalous, reason, details)

    return tuple(results)
