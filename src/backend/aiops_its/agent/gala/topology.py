"""Multi-source service dependency graph builder, merge policy, and bounded traversals."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Literal

from .config import GalaConfig
from .identity import CanonicalIdentityResolver
from .models import (
    DependencyGraph,
    EdgeObservation,
    IncidentSnapshot,
    ServiceKey,
    TraceSpan,
)


def parse_istio_traffic(
    metrics_results: list[dict[str, Any]],
    resolver: CanonicalIdentityResolver,
    observed_at: datetime | None = None,
) -> tuple[EdgeObservation, ...]:
    """Parse Istio requests metric results into directed EdgeObservations (caller -> callee)."""
    if not metrics_results:
        return ()

    obs_time = observed_at or datetime.now(timezone.utc)
    pair_calls: dict[tuple[ServiceKey, ServiceKey], float] = {}
    pair_errors: dict[tuple[ServiceKey, ServiceKey], float] = {}

    for item in metrics_results:
        metric = item.get("metric", {})
        source_name = (
            metric.get("source_workload")
            or metric.get("source_app")
            or metric.get("source_service")
        )
        dest_name = (
            metric.get("destination_workload")
            or metric.get("destination_app")
            or metric.get("destination_service")
        )

        if not source_name or not dest_name:
            continue

        caller_res = resolver.resolve(str(source_name))
        callee_res = resolver.resolve(str(dest_name))

        if caller_res.service is None or callee_res.service is None:
            continue
        if caller_res.service == callee_res.service:
            continue

        pair = (caller_res.service, callee_res.service)
        code = str(metric.get("response_code") or "200")
        values = item.get("values", [])
        count = float(values[-1][1]) if values else 1.0

        pair_calls[pair] = pair_calls.get(pair, 0.0) + count
        if code.startswith("5") or (code.isdigit() and int(code) >= 500):
            pair_errors[pair] = pair_errors.get(pair, 0.0) + count

    edges: list[EdgeObservation] = []
    for (caller, callee), calls in pair_calls.items():
        errors = pair_errors.get((caller, callee), 0.0)
        edges.append(
            EdgeObservation(
                caller=caller,
                callee=callee,
                source="istio",
                observed_at=obs_time,
                call_count=int(calls),
                error_count=int(errors),
                latency_ms=(),
                evidence_ids=(),
                propagates_failure=(errors > 0),
                causal_claim_allowed=True,
            )
        )

    edges.sort(key=lambda e: (e.caller, e.callee, e.source))
    return tuple(edges)


def extract_trace_edges(traces: tuple[TraceSpan, ...]) -> tuple[EdgeObservation, ...]:
    """Derive observed calls while preserving backend and span-kind provenance."""
    if not traces:
        return ()

    span_map = {}
    for span in traces:
        key = (span.source, span.trace_id, span.span_id)
        if key in span_map and (span_map[key] is None or replace(span_map[key], evidence_id=span.evidence_id) != span):
            span_map[key] = None
        elif key not in span_map:
            span_map[key] = span
    pair_calls: dict[tuple[ServiceKey, ServiceKey, str], int] = {}
    pair_errors: dict[tuple[ServiceKey, ServiceKey, str], int] = {}
    pair_latencies: dict[tuple[ServiceKey, ServiceKey, str], list[float]] = {}
    pair_ev_ids: dict[tuple[ServiceKey, ServiceKey, str], set[str]] = {}
    pair_time: dict[tuple[ServiceKey, ServiceKey, str], datetime] = {}

    for span in span_map.values():
        if span is None:
            continue
        if not span.parent_span_id:
            continue
        parent = span_map.get((span.source, span.trace_id, span.parent_span_id))
        if parent is None or parent.service == span.service:
            continue
        if span.kind not in ("server", "consumer", "unspecified"):
            continue
        if (parent.service.target_id, parent.service.environment, parent.service.namespace) != (
            span.service.target_id, span.service.environment, span.service.namespace,
        ):
            continue

        pair = (parent.service, span.service, span.source)
        pair_calls[pair] = pair_calls.get(pair, 0) + 1
        if span.error or parent.error:
            pair_errors[pair] = pair_errors.get(pair, 0) + 1

        if pair not in pair_latencies:
            pair_latencies[pair] = []
            pair_ev_ids[pair] = set()
            pair_time[pair] = span.started_at

        pair_latencies[pair].append(span.duration_ms)
        pair_ev_ids[pair].add(span.evidence_id)
        pair_ev_ids[pair].add(parent.evidence_id)
        if span.started_at > pair_time[pair]:
            pair_time[pair] = span.started_at

    edges: list[EdgeObservation] = []
    for pair, calls in pair_calls.items():
        errors = pair_errors.get(pair, 0)
        edges.append(
            EdgeObservation(
                caller=pair[0],
                callee=pair[1],
                source=pair[2],
                observed_at=pair_time[pair],
                call_count=calls,
                error_count=errors,
                latency_ms=tuple(sorted(pair_latencies[pair])),
                evidence_ids=tuple(sorted(pair_ev_ids[pair])),
                propagates_failure=(errors > 0),
                causal_claim_allowed=True,
            )
        )

    edges.sort(key=lambda e: (e.caller, e.callee, e.source))
    return tuple(edges)


class TopologyBuilder:
    """Merges multi-source telemetry into an immutable DependencyGraph respecting budgets."""

    def __init__(self, config: GalaConfig | None = None) -> None:
        self.config = config or GalaConfig()

    def merge(
        self,
        edges: Sequence[EdgeObservation],
        reference_time: datetime | None = None,
    ) -> DependencyGraph:
        """Merge edge observations into a DependencyGraph enforcing freshness and caps."""
        now = reference_time or datetime.now(timezone.utc)
        freshness_limit = self.config.graph_freshness_seconds

        traversable_edges: list[EdgeObservation] = []
        context_edges: list[EdgeObservation] = []

        for edge in edges:
            age = (now - edge.observed_at).total_seconds()
            is_fresh = age <= freshness_limit

            if edge.source == "registry":
                # Registry edges are structural context only
                safe_reg_edge = EdgeObservation(
                    caller=edge.caller,
                    callee=edge.callee,
                    source="registry",
                    observed_at=edge.observed_at,
                    call_count=edge.call_count,
                    error_count=edge.error_count,
                    latency_ms=edge.latency_ms,
                    evidence_ids=edge.evidence_ids,
                    propagates_failure=False,
                    causal_claim_allowed=False,
                )
                context_edges.append(safe_reg_edge)
            elif is_fresh and edge.source in ("istio", "tempo"):
                traversable_edges.append(edge)
            else:
                # Stale observed edges enter context
                context_edges.append(edge)

        # Deterministic prioritization and capping:
        # Capped at graph_edge_cap (default 1000)
        traversable_edges.sort(
            key=lambda e: (
                -(e.error_count + e.call_count),
                e.caller,
                e.callee,
                e.source,
            )
        )
        context_edges.sort(
            key=lambda e: (
                0 if e.source == "registry" else 1,
                e.caller,
                e.callee,
                e.source,
            )
        )

        capped_traversable = traversable_edges[: self.config.graph_edge_cap]
        remaining_budget = max(0, self.config.graph_edge_cap - len(capped_traversable))
        capped_context = context_edges[:remaining_budget]

        all_edges = capped_traversable + capped_context

        # Collect and bound nodes
        nodes: set[ServiceKey] = set()
        for edge in all_edges:
            nodes.add(edge.caller)
            nodes.add(edge.callee)

        sorted_nodes = tuple(sorted(nodes))[: self.config.graph_node_cap]
        allowed_nodes = set(sorted_nodes)

        final_edges = tuple(
            e for e in all_edges if e.caller in allowed_nodes and e.callee in allowed_nodes
        )
        final_traversable = tuple(
            e for e in capped_traversable if e.caller in allowed_nodes and e.callee in allowed_nodes
        )
        final_context = tuple(
            e for e in capped_context if e.caller in allowed_nodes and e.callee in allowed_nodes
        )

        return DependencyGraph(
            nodes=sorted_nodes,
            edges=final_edges,
            traversable_edges=final_traversable,
            context_edges=final_context,
        )

    def build(self, snapshot: IncidentSnapshot) -> DependencyGraph:
        """Construct DependencyGraph from snapshot traces and declared dependencies."""
        trace_edges = extract_trace_edges(snapshot.traces)
        registry_edges = snapshot.registry_dependencies
        all_edges = list(trace_edges) + list(registry_edges)
        return self.merge(all_edges, reference_time=snapshot.window_end)


def traverse(
    graph: DependencyGraph,
    start: ServiceKey,
    *,
    direction: Literal["cause", "impact"],
    depth: int = 1,
) -> tuple[ServiceKey, ...]:
    """Bounded BFS traversal along cause (outgoing) or impact (incoming) graph views."""
    if direction == "cause":
        return graph.cause_neighbors(start, depth=depth)
    if direction == "impact":
        return graph.blast_radius(start, depth=depth)
    raise ValueError(f"Unknown traversal direction: {direction}")


def cause_neighbors(graph: DependencyGraph, service: ServiceKey, depth: int = 1) -> tuple[ServiceKey, ...]:
    return graph.cause_neighbors(service, depth=depth)


def blast_radius(graph: DependencyGraph, service: ServiceKey, depth: int = 1) -> tuple[ServiceKey, ...]:
    return graph.blast_radius(service, depth=depth)


__all__ = [
    "TopologyBuilder",
    "blast_radius",
    "cause_neighbors",
    "extract_trace_edges",
    "parse_istio_traffic",
    "traverse",
]
