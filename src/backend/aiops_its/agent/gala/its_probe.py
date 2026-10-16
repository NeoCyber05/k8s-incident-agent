"""STRIX and FC-ADL for the ITS field: physical topology as graph, poll rounds as traces.

Field devices emit no traces, so each collector poll round stored in ``its_telemetry``
becomes one trace with a span per observed node. A node that is down gets
``duration_ms = timeout_ms``: STRIX phi3 (latency not explained by the callee)
then scores a down node under a live parent as root and a down node under a
down parent as a symptom. Edges run child -> parent, matching STRIX's
caller -> callee orientation (the child depends on the parent).

The same poll rounds also become z-scored metric series for FC-ADL, and the two
rankings are fused (``field_rankings`` + ``field_config``). STRIX only votes when a
node went down: without an outage it ranks latency jitter, and an equal-weight RRF
with that noise pushed degradations (thermal, fan, lens) out of top 1. When a node
is down, parent and children step 1 -> 0 in the same poll and STRIX phi3 is the
signal that separates root from symptom, so it carries most of the weight.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from aiops_its.agent.gala.config import GalaConfig
from aiops_its.agent.gala.fcadl import FcAdlLocalizer
from aiops_its.agent.gala.models import (
    DependencyGraph,
    EdgeObservation,
    IncidentScope,
    IncidentSnapshot,
    MetricPoint,
    MetricSeries,
    ModalityRanking,
    ServiceKey,
    TraceSpan,
)
from aiops_its.agent.gala.strix import StrixRanker
from aiops_its.its.topology import Topology

_NUMERIC_FIELDS = (
    "poe_watts",
    "bitrate_kbps",
    "fps",
    "frame_drop_ratio",
    "rtsp_response_latency_seconds",
    "ups_battery_ratio",
    "temperature_celsius",
    "fan_rpm",
)
# Outputs a down device stops producing; the collector omits them, but they are physically zero.
_ZERO_WHEN_DOWN = ("poe_watts", "bitrate_kbps", "fps")
# Robust z for fault onset; on the simulator sweep 10 beat 6 by 3 of 296 cases. shortcut: tuned on simulator only, re-check on real telemetry.
ONSET_Z = 10.0


def node_key(scope: IncidentScope, node_id: str) -> ServiceKey:
    return ServiceKey(scope.target_id, scope.environment, scope.namespace, node_id)


def its_dependency_graph(topology: Topology, scope: IncidentScope, observed_at: datetime) -> DependencyGraph:
    # Declared parents only: the derived switch-cabinet power edge duplicates a path via the
    # switch and would halve phi2 (out-degree) for every separately powered sensor.
    edges = tuple(
        EdgeObservation(
            caller=node_key(scope, node.id),
            callee=node_key(scope, parent_id),
            source="registry",
            observed_at=observed_at,
            call_count=0,
            error_count=0,
            latency_ms=(),
            evidence_ids=(),
            propagates_failure=True,
            causal_claim_allowed=True,
        )
        for node in topology.nodes()
        for parent_id in node.parents
        if topology.node(parent_id).kind != "site"  # sites are not observable, so never a candidate
    )
    return DependencyGraph(edges=edges)


def _utc(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _status(doc: Mapping[str, Any]) -> tuple[bool, float | None]:
    """(up, measured latency ms) of one ``its_telemetry`` measurement."""
    if doc["meta"]["kind"] == "cabinet":
        # An unreachable cabinet has no power fields; a grid loss only hurts once the UPS is empty.
        powered = bool(doc.get("power_supply_ok")) or float(doc.get("ups_battery_ratio") or 0) > 0
        return bool(doc.get("reachable")) and powered, None
    latency = doc.get("rtsp_response_latency_seconds")
    return bool(doc.get("up")), None if latency is None else float(latency) * 1000


def probe_spans(
    documents: Iterable[Mapping[str, Any]],
    topology: Topology,
    scope: IncidentScope,
    *,
    timeout_ms: float = 5000.0,
) -> tuple[TraceSpan, ...]:
    rounds: dict[datetime, dict[str, tuple[bool, float | None]]] = defaultdict(dict)
    for doc in documents:
        ts = _utc(doc["ts"])
        rounds[ts][doc["meta"]["id"]] = _status(doc)

    spans: list[TraceSpan] = []
    for ts, status in sorted(rounds.items()):
        trace_id = f"its-poll:{ts.timestamp()}"
        for node_id, (up, latency_ms) in status.items():
            node = topology.get(node_id)
            if node is None:
                continue
            parent_id = node.parents[0] if node.parents else None
            spans.append(
                TraceSpan(
                    trace_id=trace_id,
                    span_id=f"{trace_id}:{node_id}",
                    parent_span_id=f"{trace_id}:{parent_id}" if parent_id in status else None,
                    service=node_key(scope, node_id),
                    operation=f"poll {node.kind}",
                    started_at=ts,
                    duration_ms=(latency_ms or 0.0) if up else timeout_ms,
                    error=not up,
                    evidence_id=f"its_probe:{ts.timestamp()}:{node_id}",
                    source="its_probe",
                )
            )
    return tuple(spans)


def field_metric_series(
    documents: Iterable[Mapping[str, Any]],
    topology: Topology,
    scope: IncidentScope,
    tau: datetime,
) -> tuple[MetricSeries, ...]:
    """Per node and measurement, z-scored against the pre-``tau`` baseline.

    FC-ADL weighs series by raw variance shift, so unscaled lux or rpm would drown
    every other signal; values a down node stops reporting are carried forward
    (or zeroed for device outputs) so FC-ADL's null filter keeps the faulty node.
    """
    columns: dict[tuple[str, str], dict[datetime, float]] = defaultdict(dict)
    for doc in documents:
        node_id = doc["meta"]["id"]
        if topology.get(node_id) is None:
            continue
        up, _ = _status(doc)
        row = {"up": float(up)}
        row.update({name: float(doc[name]) for name in _NUMERIC_FIELDS if doc.get(name) is not None})
        row.update({name: float(value) for name, value in (doc.get("metrics") or {}).items()})
        if not up:
            row.update({name: 0.0 for name in _ZERO_WHEN_DOWN if name not in row})
        for name, value in row.items():
            columns[(node_id, name)][_utc(doc["ts"])] = value
    if not columns:
        return ()

    frame = pd.DataFrame({key: pd.Series(values) for key, values in columns.items()}).sort_index().ffill().bfill()
    baseline = frame[frame.index < tau]
    if len(baseline) < 2:
        baseline = frame
    series: list[MetricSeries] = []
    for (node_id, name), values in frame.items():
        if values.max() == values.min():
            continue  # constant: carries no correlation and would only dilute the walk
        mean = float(baseline[(node_id, name)].mean())
        std = max(float(baseline[(node_id, name)].std(ddof=0)), 1e-3 * max(abs(mean), 1.0))
        series.append(
            MetricSeries(
                series_id=f"its_probe:{node_id}:{name}",
                service=node_key(scope, node_id),
                metric_name=name,
                labels=(("service", node_id), ("__name__", name)),
                points=tuple(MetricPoint(ts.to_pydatetime(), (value - mean) / std) for ts, value in values.items()),
                evidence_id=f"its_probe:{node_id}:{name}",
            )
        )
    return tuple(series)


def _onset(series: Iterable[MetricSeries], alert_at: datetime, z: float = ONSET_Z) -> datetime | None:
    """Earliest poll before the alert where any node leaves its baseline (patient zero's first deviation).

    Alerts fire after a ``for:`` delay; splitting FC-ADL's normal/abnormal windows at the
    alert time would count the first faulty polls as normal. Median/MAD, because those
    faulty polls inflate a mean/std baseline enough to hide the deviation.
    """
    onsets = []
    for s in series:
        before = np.array([point.value for point in s.points if point.timestamp <= alert_at])
        if len(before) < 3:
            continue
        median = float(np.median(before))
        mad = max(1.4826 * float(np.median(np.abs(before - median))), 1e-3)
        onsets += [p.timestamp for p in s.points if p.timestamp <= alert_at and abs(p.value - median) / mad > z]
    return min(onsets) if onsets else None


def field_config(config: GalaConfig) -> GalaConfig:
    """Fusion and FC-ADL settings for the field; Cloud keeps ``config`` untouched.

    Weights from the simulator sweep (249 faults, alert 2 polls late): strix 0.8-0.9
    tie with routing to one ranker (236 top-1), 0.5 drops cabinet power loss to 0/7.
    """
    return config.model_copy(update={"fcadl_level_shift": True, "modality_weights": {"strix": 0.8, "fcadl": 0.2}})


def field_rankings(
    snapshot: IncidentSnapshot,
    documents: Sequence[Mapping[str, Any]],
    topology: Topology,
    config: GalaConfig,
) -> tuple[ModalityRanking, ModalityRanking]:
    """(STRIX, FC-ADL) over the poll history, to fuse with ``field_config(config)``."""
    config = field_config(config)
    scope = IncidentScope(snapshot.target_id, snapshot.environment, snapshot.namespace)
    alert_at = snapshot.tau or snapshot.window_start
    tau = _onset(field_metric_series(documents, topology, scope, alert_at), alert_at) or alert_at
    field = replace(
        snapshot,
        tau=tau,
        traces=probe_spans(documents, topology, scope),
        metrics=field_metric_series(documents, topology, scope, tau),
    )
    graph = its_dependency_graph(topology, scope, tau)
    if any(span.error and span.started_at >= tau for span in field.traces):
        strix = StrixRanker(config).rank(field, graph)
    else:
        strix = ModalityRanking(
            modality="strix",
            status="insufficient_data",
            items=(),
            reason="no field node went down after the onset: no availability evidence",
        )
    return strix, FcAdlLocalizer(config).localize(field, graph)


__all__ = [
    "field_config",
    "field_metric_series",
    "field_rankings",
    "its_dependency_graph",
    "node_key",
    "probe_spans",
]
