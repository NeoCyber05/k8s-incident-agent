"""Deterministic, bounded diagnostic bundles for candidate evaluation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
from typing import Any, Mapping

import numpy as np

from .config import GalaConfig
from .models import (
    DependencyGraph,
    DiagnosticBundle,
    EdgeObservation,
    FusionCandidate,
    IncidentSnapshot,
    LogRecord,
    MetricPoint,
    MetricSeries,
    ServiceKey,
    TraceSpan,
)
from .snapshot import derived_evidence_item
from k8s_incident_agent.agent.tools.runbooks import SearchRunbooksTool
from k8s_incident_agent.rca.evidence import EvidenceItem
from k8s_incident_agent.rca.miner import DrainPatternMiner


@dataclass(frozen=True)
class DiagnosticContext:
    graph: DependencyGraph = field(default_factory=DependencyGraph)
    config: GalaConfig = field(default_factory=GalaConfig)
    token_cap: int | None = None
    candidate: FusionCandidate | None = None
    supporting_evidence_ids: tuple[str, ...] = ()
    counter_evidence_ids: tuple[str, ...] = ()


def _normalize_log_msg(msg: str) -> str:
    return " ".join(msg.strip().split())


def _is_error_log(log: LogRecord) -> bool:
    sev = log.severity.upper()
    return (
        sev in ("ERROR", "CRITICAL", "FATAL", "EXCEPTION")
        or "exception" in log.message.lower()
        or "error" in log.message.lower()
    )


def build_diagnostic_bundle(
    snapshot: IncidentSnapshot,
    candidate: ServiceKey | FusionCandidate,
    context: DiagnosticContext | GalaConfig | None = None,
    *,
    graph: DependencyGraph | None = None,
    config: GalaConfig | None = None,
) -> DiagnosticBundle:
    """Build a bounded diagnostic bundle for a service candidate."""
    # 1. Resolve service key
    if isinstance(candidate, FusionCandidate):
        service = candidate.service
        candidate_obj: FusionCandidate | None = candidate
    else:
        service = candidate
        candidate_obj = None

    # 2. Resolve configuration & context
    if isinstance(context, DiagnosticContext):
        cfg = context.config
        dep_graph = context.graph
        token_cap = context.token_cap or cfg.diagnostic_prompt_token_cap
        supp_ids = set(context.supporting_evidence_ids)
        counter_ids = set(context.counter_evidence_ids)
        if context.candidate:
            candidate_obj = context.candidate
    elif isinstance(context, GalaConfig):
        cfg = context
        dep_graph = graph or DependencyGraph()
        token_cap = cfg.diagnostic_prompt_token_cap
        supp_ids = set()
        counter_ids = set()
    else:
        cfg = config or GalaConfig()
        dep_graph = graph or DependencyGraph()
        token_cap = cfg.diagnostic_prompt_token_cap
        supp_ids = set()
        counter_ids = set()

    if candidate_obj:
        supp_ids.update(candidate_obj.evidence_ids)

    # 3. Intersect [tau - delta, tau + delta] with snapshot window
    delta_s = cfg.diagnostic_delta_seconds
    if snapshot.tau is not None:
        target_start = snapshot.tau - timedelta(seconds=delta_s)
        target_end = snapshot.tau + timedelta(seconds=delta_s)
    else:
        target_start = snapshot.window_start
        target_end = snapshot.window_end

    actual_start = max(target_start, snapshot.window_start)
    actual_end = min(target_end, snapshot.window_end)
    window_clipped = (actual_start > target_start) or (actual_end < target_end)

    window = {
        "start": actual_start.isoformat(),
        "end": actual_end.isoformat(),
    }

    omitted_counts: dict[str, int] = {
        "logs": 0,
        "trace_spans": 0,
        "metrics": 0,
    }

    # 4. Filter metric series for service
    selected_metrics: list[MetricSeries] = []
    for s in snapshot.metrics:
        if s.service == service:
            pts = tuple(
                p for p in s.points
                if actual_start <= p.timestamp <= actual_end
            )
            if pts:
                selected_metrics.append(
                    MetricSeries(
                        series_id=s.series_id,
                        service=s.service,
                        metric_name=s.metric_name,
                        labels=s.labels,
                        points=pts,
                        evidence_id=s.evidence_id,
                    )
                )
                supp_ids.add(s.evidence_id)

    # 5. Filter & deduplicate logs
    matching_logs = [
        log for log in snapshot.logs
        if log.service == service and actual_start <= log.timestamp <= actual_end
    ]

    deduped_logs: list[LogRecord] = []
    seen_messages: set[str] = set()
    for log in matching_logs:
        norm = (log.severity, _normalize_log_msg(log.message))
        if norm not in seen_messages:
            seen_messages.add(norm)
            deduped_logs.append(log)

    error_logs = [log for log in deduped_logs if _is_error_log(log)]
    non_error_logs = [log for log in deduped_logs if not _is_error_log(log)]

    if error_logs:
        # Keep error logs chronologically ordered
        selected_logs = sorted(error_logs, key=lambda l: l.timestamp)
        omitted_counts["logs"] = len(matching_logs) - len(selected_logs)
    else:
        # Include small non-error sample (up to 10)
        selected_logs = sorted(non_error_logs, key=lambda l: l.timestamp)[:10]
        omitted_counts["logs"] = max(0, len(matching_logs) - len(selected_logs))

    for log in selected_logs:
        supp_ids.add(log.evidence_id)

    # 6. Filter & select trace spans (critical/error/slow spans first)
    matching_spans = [
        span for span in snapshot.traces
        if span.service == service and actual_start <= span.started_at <= actual_end
    ]
    total_spans = len(matching_spans)

    span_cap = min(cfg.trace_span_cap_per_service, 100)

    # Priority: 1. error=True, 2. -duration_ms, 3. started_at
    sorted_spans = sorted(
        matching_spans,
        key=lambda s: (not s.error, -s.duration_ms, s.started_at),
    )

    chosen_spans = sorted_spans[:span_cap]
    omitted_counts["trace_spans"] = max(0, total_spans - len(chosen_spans))

    # Sort selected spans chronologically
    selected_spans = sorted(chosen_spans, key=lambda s: (s.started_at, s.span_id))
    for s in selected_spans:
        supp_ids.add(s.evidence_id)

    # 7. Collect 1-hop edges from dependency graph
    edges_to_search = dep_graph.traversable_edges if dep_graph.traversable_edges else dep_graph.edges
    selected_edges = [
        edge for edge in edges_to_search
        if edge.caller == service or edge.callee == service
    ]
    for edge in selected_edges:
        supp_ids.update(edge.evidence_ids)

    # 8. Cause paths & blast radius paths
    cause_paths: tuple[ServiceKey, ...] = ()
    blast_radius_paths: tuple[ServiceKey, ...] = ()
    if cfg.graph_depth > 0:
        try:
            cause_paths = dep_graph.cause_neighbors(service, depth=cfg.graph_depth)
        except Exception:
            cause_paths = ()
        try:
            blast_radius_paths = dep_graph.blast_radius(service, depth=cfg.graph_depth)
        except Exception:
            blast_radius_paths = ()

    # 9. Missing information
    missing_info: list[str] = []
    if not selected_metrics:
        missing_info.append("missing:metrics")
    if not selected_logs:
        missing_info.append("missing:logs")
    if not selected_spans:
        missing_info.append("missing:traces")
    for src in snapshot.unavailable_sources:
        missing_info.append(f"unavailable_source:{src}")

    all_evidence_ids = sorted(supp_ids | counter_ids | set(snapshot.base_evidence_ids))

    # 10. Token budgeting estimation
    bundle_id = f"diag-{service.service_name}-{int(actual_start.timestamp())}"

    # Estimate token size
    sample_payload = {
        "service": service.service_name,
        "logs": len(selected_logs),
        "traces": len(selected_spans),
        "metrics": len(selected_metrics),
        "edges": len(selected_edges),
    }
    estimated_tokens = max(100, len(json.dumps(sample_payload)) * 4)

    return DiagnosticBundle(
        service=service,
        bundle_id=bundle_id,
        window=window,
        metrics=tuple(selected_metrics),
        logs=tuple(selected_logs),
        trace_spans=tuple(selected_spans),
        edges=tuple(selected_edges),
        cause_paths=cause_paths,
        blast_radius_paths=blast_radius_paths,
        supporting_evidence_ids=tuple(sorted(supp_ids)),
        counter_evidence_ids=tuple(sorted(counter_ids)),
        evidence_ids=tuple(all_evidence_ids),
        missing_information=tuple(missing_info),
        unavailable_sources=snapshot.unavailable_sources,
        window_clipped=window_clipped,
        omitted_counts=omitted_counts,
        prompt_token_estimate=estimated_tokens,
    )


def bundle_to_evidence(
    bundle: DiagnosticBundle,
    snapshot: IncidentSnapshot,
) -> EvidenceItem:
    """Serialize a DiagnosticBundle to a persistent, deterministic EvidenceItem."""
    payload = [bundle.model_dump(mode="json")]
    parameters = {
        "service": bundle.service.service_name,
        "bundle_id": bundle.bundle_id,
    }
    return derived_evidence_item(
        "DIAGNOSTIC",
        snapshot,
        payload,
        parameters=parameters,
    )


async def build_shared_diagnostic_bundle(
    snapshot: IncidentSnapshot,
    top_candidates: Sequence[FusionCandidate],
    *,
    graph: DependencyGraph | None = None,
    config: GalaConfig | None = None,
    runbooks_tool: Any | None = None,
    out_runbook_items: list[EvidenceItem] | None = None,
) -> DiagnosticBundle:
    """Build a consolidated diagnostic bundle covering the Top-3 candidates for 1-shot synthesis.

    Includes:
    - Metrics: Series around tau for candidates.
    - Logs: Drain-mined templates (SPIKE / NEW_PATTERN / error) plus 3-5 normal lines as counter-evidence.
    - Traces: Error spans and P95 latency spans for candidate services.
    - Runbooks: SOP documentation looked up via SearchRunbooksTool.
    """
    cfg = config or GalaConfig()
    dep_graph = graph or DependencyGraph()
    candidates = list(top_candidates)[:3]
    if not candidates:
        raise ValueError("top_candidates must contain at least 1 candidate")

    primary_candidate = candidates[0]
    primary_service = primary_candidate.service
    candidate_services = [c.service for c in candidates]
    candidate_services_set = set(candidate_services)

    delta_s = cfg.diagnostic_delta_seconds
    if snapshot.tau is not None:
        target_start = snapshot.tau - timedelta(seconds=delta_s)
        target_end = snapshot.tau + timedelta(seconds=delta_s)
    else:
        target_start = snapshot.window_start
        target_end = snapshot.window_end

    actual_start = max(target_start, snapshot.window_start)
    actual_end = min(target_end, snapshot.window_end)
    window_clipped = (actual_start > target_start) or (actual_end < target_end)

    window = {
        "start": actual_start.isoformat(),
        "end": actual_end.isoformat(),
    }

    supp_ids: set[str] = set()
    counter_ids: set[str] = set()
    for c in candidates:
        supp_ids.update(c.evidence_ids)

    # 1. Metrics for Top-3 candidates
    selected_metrics: list[MetricSeries] = []
    for s in snapshot.metrics:
        if s.service in candidate_services_set:
            pts = tuple(
                p for p in s.points
                if actual_start <= p.timestamp <= actual_end
            )
            if pts:
                selected_metrics.append(
                    MetricSeries(
                        series_id=s.series_id,
                        service=s.service,
                        metric_name=s.metric_name,
                        labels=s.labels,
                        points=pts,
                        evidence_id=s.evidence_id,
                    )
                )
                supp_ids.add(s.evidence_id)

    # 2. Logs via DrainPatternMiner
    miner = DrainPatternMiner()
    selected_logs: list[LogRecord] = []
    counter_logs: list[LogRecord] = []

    for svc in candidate_services:
        svc_logs = [
            l for l in snapshot.logs
            if l.service == svc and actual_start <= l.timestamp <= actual_end
        ]
        err_logs = [l for l in svc_logs if _is_error_log(l)]
        norm_logs = [l for l in svc_logs if not _is_error_log(l)]

        seen_patterns: set[str] = set()
        for l in err_logs:
            tpl = miner.mine(l.message)
            if tpl not in seen_patterns:
                seen_patterns.add(tpl)
                selected_logs.append(l)
                supp_ids.add(l.evidence_id)

        if len(seen_patterns) < 5:
            for l in err_logs[:5]:
                if l not in selected_logs:
                    selected_logs.append(l)
                    supp_ids.add(l.evidence_id)

        for l in norm_logs[:5]:
            counter_logs.append(l)
            counter_ids.add(l.evidence_id)

    # 3. Traces: Error spans & P95 latency spans
    selected_spans: list[TraceSpan] = []
    for svc in candidate_services:
        svc_spans = [
            s for s in snapshot.traces
            if s.service == svc and actual_start <= s.started_at <= actual_end
        ]
        if not svc_spans:
            continue
        durations = np.array([s.duration_ms for s in svc_spans], dtype=float)
        p95_thr = float(np.percentile(durations, 95)) if len(durations) > 0 else 0.0

        for s in svc_spans:
            if s.error or s.duration_ms >= p95_thr:
                selected_spans.append(s)
                supp_ids.add(s.evidence_id)

    # 4. Dependency edges
    selected_edges: list[EdgeObservation] = []
    for edge in (dep_graph.traversable_edges or dep_graph.edges):
        if edge.caller in candidate_services_set or edge.callee in candidate_services_set:
            selected_edges.append(edge)
            supp_ids.update(edge.evidence_ids)

    # 5. Search Runbooks for candidates
    rb_items: list[EvidenceItem] = []
    try:
        tool = runbooks_tool or SearchRunbooksTool()
        for svc in candidate_services:
            res = await tool.execute(query=f"{svc.service_name} incident error", service=svc.service_name, max_results=2)
            if res.status == "success" and res.evidence_items:
                rb_items.extend(res.evidence_items)
    except Exception:
        pass

    if out_runbook_items is not None:
        out_runbook_items.extend(rb_items)

    runbook_evidence_ids = {it.id for it in rb_items}

    # Filter out fake ids
    clean_supp = {eid for eid in supp_ids if not eid.startswith("ev-gala-localization-")}
    clean_counter = {eid for eid in counter_ids if not eid.startswith("ev-gala-localization-")}
    all_evidence = sorted(clean_supp | clean_counter | runbook_evidence_ids | set(snapshot.base_evidence_ids))

    cause_paths: tuple[ServiceKey, ...] = ()
    blast_radius_paths: tuple[ServiceKey, ...] = ()
    if cfg.graph_depth > 0:
        try:
            cause_paths = dep_graph.cause_neighbors(primary_service, depth=cfg.graph_depth)
        except Exception:
            cause_paths = ()
        try:
            blast_radius_paths = dep_graph.blast_radius(primary_service, depth=cfg.graph_depth)
        except Exception:
            blast_radius_paths = ()

    missing_info: list[str] = []
    if not selected_metrics:
        missing_info.append("missing:metrics")
    if not selected_logs:
        missing_info.append("missing:logs")
    if not selected_spans:
        missing_info.append("missing:traces")
    for src in snapshot.unavailable_sources:
        missing_info.append(f"unavailable_source:{src}")

    bundle_id = f"diag-shared-{primary_service.service_name}-{int(actual_start.timestamp())}"
    sample_payload = {
        "services": [s.service_name for s in candidate_services],
        "logs": len(selected_logs),
        "traces": len(selected_spans),
        "metrics": len(selected_metrics),
        "edges": len(selected_edges),
    }
    estimated_tokens = max(150, len(json.dumps(sample_payload)) * 4)

    return DiagnosticBundle(
        service=primary_service,
        bundle_id=bundle_id,
        window=window,
        metrics=tuple(selected_metrics),
        logs=tuple(selected_logs + counter_logs),
        trace_spans=tuple(selected_spans),
        edges=tuple(selected_edges),
        cause_paths=cause_paths,
        blast_radius_paths=blast_radius_paths,
        supporting_evidence_ids=tuple(sorted(clean_supp)),
        counter_evidence_ids=tuple(sorted(clean_counter)),
        evidence_ids=tuple(all_evidence),
        missing_information=tuple(missing_info),
        unavailable_sources=snapshot.unavailable_sources,
        window_clipped=window_clipped,
        omitted_counts={"logs": 0, "trace_spans": 0, "metrics": 0},
        prompt_token_estimate=estimated_tokens,
    )


__all__ = [
    "DiagnosticBundle",
    "DiagnosticContext",
    "build_diagnostic_bundle",
    "build_shared_diagnostic_bundle",
    "bundle_to_evidence",
]
