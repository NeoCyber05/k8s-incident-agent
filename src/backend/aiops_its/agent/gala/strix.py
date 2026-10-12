"""Reproducible STRIX trace ranking based on span statistics, PageRank, and RRF."""

from __future__ import annotations

from collections import defaultdict
import math
from typing import Mapping

import networkx as nx
import numpy as np

from .config import GalaConfig
from .models import (
    DependencyGraph,
    IncidentSnapshot,
    ModalityRanking,
    ModalityScore,
    ServiceKey,
    TraceSpan,
)


def validate_trace_quality(
    snapshot: IncidentSnapshot,
    config: GalaConfig | None = None,
    graph: DependencyGraph | None = None,
) -> tuple[bool, str | None]:
    """Validate trace telemetry quality against sample count, time coverage, and topology alignment."""
    cfg = config or GalaConfig()
    min_samples = cfg.strix_min_samples
    delta_s = cfg.diagnostic_delta_seconds

    if not snapshot.traces:
        return False, "no trace spans in incident snapshot"

    if len(snapshot.traces) < min_samples:
        return False, f"fewer than {min_samples} trace spans in snapshot (got {len(snapshot.traces)})"

    # Time delta check
    ref_time = snapshot.tau or snapshot.window_start
    aligned_spans = [
        s for s in snapshot.traces
        if abs((s.started_at - ref_time).total_seconds()) <= delta_s
    ]
    if len(aligned_spans) < min_samples:
        return False, (
            f"fewer than {min_samples} trace spans within diagnostic_delta_seconds "
            f"({delta_s}s) of incident (got {len(aligned_spans)})"
        )

    # Caller-callee relationship check:
    # 1. Look for parent-child link between distinct services in traces
    span_by_id = {s.span_id: s for s in snapshot.traces}
    has_caller_callee = False
    for s in snapshot.traces:
        if s.parent_span_id and s.parent_span_id in span_by_id:
            parent = span_by_id[s.parent_span_id]
            if parent.service != s.service:
                has_caller_callee = True
                break

    # 2. Alternatively check if dependency graph contains an edge connecting trace services
    if not has_caller_callee and graph is not None:
        trace_services = {s.service for s in snapshot.traces}
        for edge in (graph.traversable_edges or graph.edges):
            if edge.caller in trace_services and edge.callee in trace_services and edge.caller != edge.callee:
                has_caller_callee = True
                break

    if not has_caller_callee:
        return False, "no valid caller-callee relationship observed across trace spans"

    return True, None


class StrixRanker:
    """Ranks root-cause candidate services using trace telemetry (STRIX)."""

    def __init__(self, config: GalaConfig) -> None:
        self.config = config

    def rank(
        self,
        snapshot: IncidentSnapshot,
        graph: DependencyGraph,
    ) -> ModalityRanking:
        is_valid, reason = validate_trace_quality(snapshot, self.config, graph)
        if not is_valid:
            return ModalityRanking(
                modality="strix",
                status="insufficient_data",
                items=(),
                reason=reason,
                metadata={"graph_orientation": "caller_to_callee"},
            )

        # 1. Group trace spans by canonical service
        spans_by_service: dict[ServiceKey, list[TraceSpan]] = defaultdict(list)
        for span in snapshot.traces:
            spans_by_service[span.service].append(span)

        candidate_services = sorted(spans_by_service.keys())
        if not candidate_services:
            return ModalityRanking(
                modality="strix",
                status="insufficient_data",
                items=(),
                reason="no candidate services found in trace spans",
                metadata={"graph_orientation": "caller_to_callee"},
            )

        # 2. Build graph for PageRank (caller -> callee)
        edges = graph.traversable_edges if graph.traversable_edges else graph.edges
        all_nodes = sorted(set(graph.nodes) | set(candidate_services))

        G = nx.DiGraph()
        for node in all_nodes:
            G.add_node(node)
        for edge in edges:
            G.add_edge(edge.caller, edge.callee)

        # Compute PageRank on caller -> callee
        if len(all_nodes) <= 1:
            pr_scores = {node: 1.0 for node in all_nodes}
        else:
            personalization = {node: 1.0 / len(all_nodes) for node in all_nodes}
            try:
                pr_scores = nx.pagerank(
                    G,
                    alpha=self.config.pagerank_damping,
                    tol=self.config.pagerank_tolerance,
                    max_iter=self.config.pagerank_max_iterations,
                    personalization=personalization,
                )
            except (nx.PowerIterationFailedConvergence, ZeroDivisionError):
                pr_scores = {node: 1.0 / len(all_nodes) for node in all_nodes}

        # 3. Compute span stats & features per candidate service
        p50_map: dict[ServiceKey, float] = {}
        p99_map: dict[ServiceKey, float] = {}
        avg_latencies: dict[ServiceKey, float] = {}
        total_latencies: dict[ServiceKey, float] = {}
        counts: dict[ServiceKey, int] = {}
        exclusions_map: dict[ServiceKey, list[str]] = defaultdict(list)

        phi1_map: dict[ServiceKey, float] = {}
        phi2_map: dict[ServiceKey, float] = {}
        phi3_map: dict[ServiceKey, float] = {}

        floor = self.config.latency_floor_ms

        for service in candidate_services:
            spans = spans_by_service[service]
            durations = np.array([s.duration_ms for s in spans], dtype=float)
            n_samples = len(durations)
            counts[service] = n_samples

            p50 = float(np.percentile(durations, 50))
            p99 = float(np.percentile(durations, 99))
            avg_lat = float(np.mean(durations))
            tot_lat = float(np.sum(durations))

            p50_map[service] = p50
            p99_map[service] = p99
            avg_latencies[service] = avg_lat
            total_latencies[service] = tot_lat

            # phi1
            if n_samples < self.config.strix_min_samples:
                exclusions_map[service].append("phi1:insufficient_samples")
            else:
                phi1_map[service] = p99 / max(p50, floor)

            # phi2
            in_deg = G.in_degree(service) if service in G else 0
            out_deg = G.out_degree(service) if service in G else 0
            pr = pr_scores.get(service, 0.0)
            phi2_map[service] = pr * (1 + in_deg) / (1 + out_deg)

        # phi3 requires avg_latencies of callees
        for service in candidate_services:
            callees = list(G.successors(service)) if service in G else []
            callee_avgs = [avg_latencies[u] for u in callees if u in avg_latencies]
            max_callee_avg = max(callee_avgs) if callee_avgs else 0.0
            avg_lat = avg_latencies[service]
            ratio = max_callee_avg / max(avg_lat, floor)
            factor = max(0.0, 1.0 - ratio)
            phi3_map[service] = total_latencies[service] * factor

        # 4. Rank each valid feature descending, tie-breaking by canonical ServiceKey
        rank_phi1: dict[ServiceKey, int] = {}
        if phi1_map:
            sorted_phi1 = sorted(phi1_map.keys(), key=lambda s: (-phi1_map[s], s))
            for r, s in enumerate(sorted_phi1, start=1):
                rank_phi1[s] = r

        rank_phi2: dict[ServiceKey, int] = {}
        sorted_phi2 = sorted(phi2_map.keys(), key=lambda s: (-phi2_map[s], s))
        for r, s in enumerate(sorted_phi2, start=1):
            rank_phi2[s] = r

        rank_phi3: dict[ServiceKey, int] = {}
        sorted_phi3 = sorted(phi3_map.keys(), key=lambda s: (-phi3_map[s], s))
        for r, s in enumerate(sorted_phi3, start=1):
            rank_phi3[s] = r

        # 5. Compute RRF score
        epsilon = self.config.rrf_epsilon
        rrf_scores: dict[ServiceKey, float] = {}

        for service in candidate_services:
            score = 0.0
            if service in rank_phi1:
                score += 1.0 / (epsilon + rank_phi1[service])
            if service in rank_phi2:
                score += 1.0 / (epsilon + rank_phi2[service])
            if service in rank_phi3:
                score += 1.0 / (epsilon + rank_phi3[service])
            rrf_scores[service] = score

        # 6. Final sort descending by RRF score, tie-breaking by canonical ServiceKey
        final_sorted = sorted(candidate_services, key=lambda s: (-rrf_scores[s], s))

        items: list[ModalityScore] = []
        for rank, service in enumerate(final_sorted, start=1):
            spans = spans_by_service[service]
            ev_ids = tuple(sorted({s.evidence_id for s in spans}))
            in_deg = G.in_degree(service) if service in G else 0
            out_deg = G.out_degree(service) if service in G else 0

            feat: dict[str, float] = {
                "in_degree": float(in_deg),
                "out_degree": float(out_deg),
                "pagerank": float(pr_scores.get(service, 0.0)),
                "sample_count": float(counts[service]),
                "p50_ms": float(p50_map[service]),
                "p99_ms": float(p99_map[service]),
                "avg_latency_ms": float(avg_latencies[service]),
                "total_latency_ms": float(total_latencies[service]),
                "phi2": float(phi2_map[service]),
                "phi3": float(phi3_map[service]),
                "rank_phi2": float(rank_phi2[service]),
                "rank_phi3": float(rank_phi3[service]),
            }
            if service in phi1_map:
                feat["phi1"] = float(phi1_map[service])
                feat["rank_phi1"] = float(rank_phi1[service])

            items.append(
                ModalityScore(
                    service=service,
                    score=float(rrf_scores[service]),
                    rank=rank,
                    evidence_ids=ev_ids,
                    features=feat,
                    exclusions=tuple(exclusions_map[service]),
                )
            )

        return ModalityRanking(
            modality="strix",
            status="ok",
            items=tuple(items),
            reason=None,
            metadata={
                "epsilon": float(epsilon),
                "min_samples": int(self.config.strix_min_samples),
                "graph_orientation": "caller_to_callee",
            },
        )


__all__ = ["StrixRanker", "validate_trace_quality"]
