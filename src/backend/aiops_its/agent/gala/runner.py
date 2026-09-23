"""Orchestration runner executing the end-to-end GALA+ pipeline."""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

from aiops_its.agent.incident.state import IncidentGraphState
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.metrics import (
    aiops_gala_citation_failures_total,
    aiops_gala_investigated_nodes,
    aiops_gala_llm_attempts_total,
    aiops_gala_llm_tokens_total,
    aiops_gala_modality_agreement,
    aiops_gala_phase_duration_seconds,
    aiops_gala_run_duration_seconds,
    aiops_gala_rwr_convergence_total,
    aiops_gala_rwr_mass_error,
    aiops_gala_source_coverage,
    aiops_gala_stop_reason_total,
    aiops_gala_validation_failures_total,
)
from aiops_its.rca.evidence import EvidenceBundle, EvidenceCollector
from aiops_its.rca.providers import LlmProvider, StructuredLlmProvider
from aiops_its.rca.trace import (
    TraceEventDraft,
    TraceEventKind,
    TraceEventStatus,
    TraceRecorder,
)

from .baro import BaroAdapter
from .bundles import build_diagnostic_bundle, bundle_to_evidence
from .config import GalaConfig
from .fcadl import FcAdlLocalizer
from .fusion import fuse_rankings
from .graph import run_graph_guided_investigation, synthesize_result
from .snapshot import build_incident_snapshot, derived_evidence_item
from .strix import StrixRanker
from .topology import TopologyBuilder

logger = logging.getLogger("aiops_its.agent.gala.runner")


async def run_gala_graph(
    alert: Any,
    evidence_collector: EvidenceCollector,
    llm_provider: LlmProvider | StructuredLlmProvider,
    *,
    run_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    bundle: Optional[EvidenceBundle] = None,
    checkpointer: Optional[Any] = None,
    trace_recorder: Optional[TraceRecorder] = None,
    config: Optional[GalaConfig] = None,
    **kwargs: Any,
) -> IncidentGraphState:
    """Execute the GALA+ graph-augmented root cause analysis pipeline."""
    run_start_time = time.perf_counter()
    resolved_trace_recorder = trace_recorder or TraceRecorder()
    cfg = config or GalaConfig.from_settings(settings)
    current_bundle = bundle or EvidenceBundle(
        alert_id=getattr(alert, "id", "unknown-alert"),
        window={},
        items=[],
    )

    resolved_trace_recorder.record(
        TraceEventDraft(
            phase="gala_pipeline",
            kind=TraceEventKind.PHASE,
            status=TraceEventStatus.RUNNING,
            observation_summary="Started GALA+ graph-augmented RCA investigation.",
        )
    )

    try:
        # 1. Build immutable incident snapshot
        t_phase = time.perf_counter()
        trace_provider = getattr(evidence_collector, "trace_client", None)
        service_registry = getattr(evidence_collector, "service_registry", None)
        snapshot = await build_incident_snapshot(
            alert=alert,
            bundle=current_bundle,
            trace_provider=trace_provider,
            service_registry=service_registry,
            config=cfg,
        )
        aiops_gala_phase_duration_seconds.labels(phase="snapshot").observe(time.perf_counter() - t_phase)

        # Record source coverage
        aiops_gala_source_coverage.labels(source="metrics").set(1.0 if snapshot.metrics else 0.0)
        aiops_gala_source_coverage.labels(source="traces").set(1.0 if snapshot.traces else 0.0)
        aiops_gala_source_coverage.labels(source="logs").set(1.0 if snapshot.logs else 0.0)

        # 2. Build multi-source dependency graph
        t_phase = time.perf_counter()
        builder = TopologyBuilder(config=cfg)
        graph = builder.build(snapshot)
        aiops_gala_source_coverage.labels(source="topology").set(1.0 if bool(graph.edges) else 0.0)
        aiops_gala_phase_duration_seconds.labels(phase="topology").observe(time.perf_counter() - t_phase)

        if graph.edges:
            graph_payload = [
                {
                    "caller": e.caller.service_name,
                    "callee": e.callee.service_name,
                    "source": e.source,
                    "propagates_failure": e.propagates_failure,
                }
                for e in graph.edges[:50]
            ]
            graph_ev = derived_evidence_item("GRAPH", snapshot, graph_payload)
            current_bundle.items.append(graph_ev)

        # 3. Localizers: FC-ADL, BARO, STRIX
        t_phase = time.perf_counter()
        fcadl = FcAdlLocalizer(config=cfg)
        fcadl_rank = fcadl.localize(snapshot, graph)
        aiops_gala_phase_duration_seconds.labels(phase="fcadl").observe(time.perf_counter() - t_phase)

        if fcadl_rank.status == "ok":
            if "rwr_converged" in fcadl_rank.metadata:
                aiops_gala_rwr_convergence_total.labels(
                    converged=str(fcadl_rank.metadata["rwr_converged"]).lower()
                ).inc()
            if "rwr_mass_error" in fcadl_rank.metadata:
                aiops_gala_rwr_mass_error.set(float(fcadl_rank.metadata["rwr_mass_error"]))

        t_phase = time.perf_counter()
        baro = BaroAdapter(config=cfg)
        baro_rank = baro.rank(snapshot, fcadl_tau=snapshot.tau)
        aiops_gala_phase_duration_seconds.labels(phase="baro").observe(time.perf_counter() - t_phase)

        t_phase = time.perf_counter()
        strix = StrixRanker(config=cfg)
        strix_rank = strix.rank(snapshot, graph)
        aiops_gala_phase_duration_seconds.labels(phase="strix").observe(time.perf_counter() - t_phase)

        # 4. Multi-modality Fusion
        t_phase = time.perf_counter()
        fusion_result = fuse_rankings([baro_rank, fcadl_rank, strix_rank], cfg)
        aiops_gala_phase_duration_seconds.labels(phase="fusion").observe(time.perf_counter() - t_phase)

        if fusion_result.status != "ok" or not fusion_result.top_candidates:
            aiops_gala_stop_reason_total.labels(reason="insufficient_data").inc()
            aiops_gala_run_duration_seconds.labels(status="insufficient_data").observe(time.perf_counter() - run_start_time)
            resolved_trace_recorder.record(
                TraceEventDraft(
                    phase="gala_fusion",
                    kind=TraceEventKind.EXECUTION_RESULT,
                    status=TraceEventStatus.UNAVAILABLE,
                    observation_summary="GALA+ fusion yielded insufficient data.",
                )
            )
            return {
                "status": "insufficient_data",
                "bundle": current_bundle,
                "analysis_result": None,
                "trace_events": list(resolved_trace_recorder.events),
                "error": fusion_result.reason or "INSUFFICIENT_DATA",
            }

        # Record modality agreement
        primary_cand = fusion_result.top_candidates[0]
        aiops_gala_modality_agreement.set(float(primary_cand.modality_agreement))

        # 5. Persist Localization Evidence
        loc_payload = [
            {
                "service": c.service.service_name,
                "rank": c.rank,
                "score": c.score,
                "confidence": c.confidence,
                "modality_agreement": c.modality_agreement,
            }
            for c in fusion_result.top_candidates
        ]
        loc_ev = derived_evidence_item("LOCALIZATION", snapshot, loc_payload)
        current_bundle.items.append(loc_ev)

        # 6. Build Diagnostic Bundles and serialize as evidence
        for candidate in fusion_result.top_candidates:
            diag_bundle = build_diagnostic_bundle(snapshot, candidate, graph=graph, config=cfg)
            diag_ev = bundle_to_evidence(diag_bundle, snapshot)
            current_bundle.items.append(diag_ev)

        # 7. Structured Graph Investigation
        t_phase = time.perf_counter()
        primary_bundle = build_diagnostic_bundle(snapshot, primary_cand, graph=graph, config=cfg)

        memory = await run_graph_guided_investigation(
            top_candidates=fusion_result.top_candidates,
            graph=graph,
            bundle_builder=lambda svc: build_diagnostic_bundle(snapshot, svc, graph=graph, config=cfg),
            provider=llm_provider,  # type: ignore[arg-type]
            config=cfg,
        )
        aiops_gala_phase_duration_seconds.labels(phase="investigation").observe(time.perf_counter() - t_phase)

        # Record investigation observability metrics
        aiops_gala_investigated_nodes.set(len(memory.evaluated_services))
        if memory.input_tokens > 0:
            aiops_gala_llm_tokens_total.labels(token_type="prompt").inc(memory.input_tokens)
        if memory.output_tokens > 0:
            aiops_gala_llm_tokens_total.labels(token_type="completion").inc(memory.output_tokens)
        total_tokens = memory.input_tokens + memory.output_tokens
        if total_tokens > 0:
            aiops_gala_llm_tokens_total.labels(token_type="total").inc(total_tokens)
            aiops_gala_llm_attempts_total.labels(outcome="success").inc()

        for flag in memory.quality_flags:
            if "validation" in flag:
                aiops_gala_validation_failures_total.labels(validator="investigator_output").inc()
            if "timeout" in flag:
                aiops_gala_stop_reason_total.labels(reason="timeout").inc()
            if "token_budget" in flag:
                aiops_gala_stop_reason_total.labels(reason="budget_exhausted").inc()

        if not any(f in memory.quality_flags for f in ("timeout", "token_budget")):
            aiops_gala_stop_reason_total.labels(reason="confidence_or_budget").inc()

        # 8. Structured Synthesis and Remediation
        t_phase = time.perf_counter()
        analysis_result = await synthesize_result(
            memory=memory,
            primary_bundle=primary_bundle,
            provider=llm_provider,  # type: ignore[arg-type]
            config=cfg,
            top_candidates=fusion_result.top_candidates,
        )
        aiops_gala_phase_duration_seconds.labels(phase="synthesis").observe(time.perf_counter() - t_phase)

        resolved_trace_recorder.record(
            TraceEventDraft(
                phase="gala_pipeline",
                kind=TraceEventKind.PHASE,
                status=TraceEventStatus.COMPLETED,
                observation_summary="GALA+ RCA pipeline successfully completed.",
            )
        )

        aiops_gala_run_duration_seconds.labels(status="completed").observe(time.perf_counter() - run_start_time)

        return {
            "status": "completed",
            "bundle": current_bundle,
            "analysis_result": analysis_result,
            "trace_events": list(resolved_trace_recorder.events),
        }

    except Exception as ex:
        logger.warning(f"GALA+ pipeline failed with exception: {ex}", exc_info=True)
        aiops_gala_stop_reason_total.labels(reason="error").inc()
        aiops_gala_run_duration_seconds.labels(status="failed").observe(time.perf_counter() - run_start_time)
        resolved_trace_recorder.record(
            TraceEventDraft(
                phase="gala_pipeline",
                kind=TraceEventKind.PHASE,
                status=TraceEventStatus.FAILED,
                observation_summary=f"GALA+ RCA pipeline failed: {ex}",
            )
        )
        return {
            "status": "failed",
            "bundle": current_bundle,
            "analysis_result": None,
            "trace_events": list(resolved_trace_recorder.events),
            "error": str(ex),
        }
