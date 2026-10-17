"""Orchestration runner executing the end-to-end GALA+ pipeline."""

from __future__ import annotations

import logging
import time
from datetime import timedelta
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

from aiops_its.agent.incident.graph import is_its_alert, its_alert_node
from aiops_its.agent.tools import ToolRegistry, build_default_tool_registry
from aiops_its.agent.tools.its import LocateItsUpstreamFailureTool
from aiops_its.its.telemetry.repository import TelemetryRepository
from aiops_its.its.topology import Topology, load_configured_topology
from aiops_its.platform_kernel.mongo import get_mongo_database
from aiops_its.rca.evidence import EvidenceItem

from .agentic import ScopedToolGateway, run_agentic_investigation
from .bundles import build_diagnostic_bundle, build_shared_diagnostic_bundle, bundle_to_evidence
from .config import GalaConfig
from .fcadl import FcAdlLocalizer
from .fusion import fuse_rankings
from .graph import run_direct_synthesis, synthesize_result
from .hypotheses import build_investigation_hypotheses
from .its_probe import field_config, field_rankings
from .models import FusionCandidate, IncidentSnapshot, ModalityRanking, ServiceKey
from .snapshot import build_incident_snapshot, derived_evidence_item
from .strix import StrixRanker
from .topology import TopologyBuilder

logger = logging.getLogger("aiops_its.agent.gala.runner")

# Agent-team quality flags that are counted verbatim as investigation stop reasons.
_AGENT_FAILURE_FLAGS = frozenset(
    {"agent_llm_error", "agent_step_limit_reached", "agent_recursion_limit", "agent_error"}
)


async def _its_field_rankings(
    snapshot: IncidentSnapshot, topology: Topology, node_id: str, cfg: GalaConfig
) -> tuple[ModalityRanking, ...] | None:
    """Rank the alert site's poll history; None when the history is unavailable or too thin."""
    node = topology.get(node_id)
    if node is None:
        return None
    ref = snapshot.tau or snapshot.window_start
    delta = timedelta(seconds=cfg.diagnostic_delta_seconds)
    try:
        docs = await TelemetryRepository(get_mongo_database()).site_window(node.site_id, ref - delta, ref + delta)
    except Exception as ex:
        logger.warning(f"its_telemetry_unavailable: {ex}")
        return None
    rankings = field_rankings(snapshot, docs, topology, cfg)
    return rankings if any(ranking.status == "ok" for ranking in rankings) else None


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
    tool_registry: Optional[ToolRegistry] = None,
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

        # 3. Localizers: FC-ADL, STRIX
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
        strix = StrixRanker(config=cfg)
        strix_rank = strix.rank(snapshot, graph)
        aiops_gala_phase_duration_seconds.labels(phase="strix").observe(time.perf_counter() - t_phase)

        # ITS Upstream failure detection for field alerts
        its_upstream_candidate = None
        its_rankings: tuple[ModalityRanking, ...] | None = None
        if is_its_alert(alert):
            its_node = its_alert_node(alert)
            if its_node:
                try:
                    topology = load_configured_topology()
                    its_rankings = await _its_field_rankings(snapshot, topology, its_node, cfg)
                    prom_url = getattr(evidence_collector, "prometheus_url", None)
                    transport = getattr(evidence_collector, "transport", None)
                    tool = LocateItsUpstreamFailureTool(
                        topology=topology,
                        prometheus_url=prom_url,
                        transport=transport,
                    )
                    up_res = await tool.execute(node_id=its_node)
                    if up_res.status == "success" and up_res.data and up_res.data.get("suspected_root"):
                        suspected = up_res.data["suspected_root"]
                        suspected_node_id = suspected["node_id"]
                        root_svc = ServiceKey(
                            snapshot.target_id,
                            snapshot.environment,
                            snapshot.namespace,
                            suspected_node_id,
                        )
                        ev_ids = []
                        if up_res.evidence_items:
                            for item in up_res.evidence_items:
                                current_bundle.items.append(item)
                                ev_ids.append(item.id)
                        its_upstream_candidate = FusionCandidate(
                            service=root_svc,
                            rank=1,
                            score=1.0,
                            modality_agreement=1.0,
                            mean_percentile=1.0,
                            modality_ranks={"its_upstream": 1},
                            evidence_ids=tuple(sorted(set(ev_ids))),
                            confidence=0.9,
                            confidence_components={"its_upstream_patient_zero": 1.0},
                        )
                except Exception as ex:
                    logger.warning(f"Failed to locate ITS upstream failure: {ex}")

        # 4. Multi-modality Fusion
        t_phase = time.perf_counter()
        # Field alerts fuse STRIX/FC-ADL over site telemetry (see its_probe); Cloud is unchanged.
        fusion_result = fuse_rankings(
            its_rankings or [fcadl_rank, strix_rank],
            field_config(cfg) if its_rankings else cfg,
            its_upstream_candidate=its_upstream_candidate,
        )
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

        # 6. Branch according to investigation_mode
        if cfg.investigation_mode == "direct_synthesis":
            t_phase = time.perf_counter()
            runbook_items: list[EvidenceItem] = []
            shared_bundle = await build_shared_diagnostic_bundle(
                snapshot=snapshot,
                top_candidates=fusion_result.top_candidates,
                graph=graph,
                config=cfg,
                out_runbook_items=runbook_items,
            )
            for r_item in runbook_items:
                current_bundle.items.append(r_item)

            shared_ev = bundle_to_evidence(shared_bundle, snapshot)
            current_bundle.items.append(shared_ev)

            runbook_eids = {it.id for it in runbook_items}
            analysis_result = await run_direct_synthesis(
                bundle=shared_bundle,
                top_candidates=fusion_result.top_candidates,
                provider=llm_provider,  # type: ignore[arg-type]
                config=cfg,
                runbook_evidence_ids=runbook_eids,
            )
            aiops_gala_phase_duration_seconds.labels(phase="synthesis").observe(time.perf_counter() - t_phase)
            analysis_result = analysis_result.model_copy(
                update={
                    "hypotheses": build_investigation_hypotheses(
                        top_candidates=fusion_result.top_candidates,
                        analysis_result=analysis_result,
                    )
                }
            )
            aiops_gala_investigated_nodes.set(len(fusion_result.top_candidates))
            aiops_gala_stop_reason_total.labels(reason="direct_synthesis_completed").inc()
        else:
            # Agentic graph investigation: one ReAct investigator agent per top-k candidate.
            for candidate in fusion_result.top_candidates:
                diag_bundle = build_diagnostic_bundle(snapshot, candidate, graph=graph, config=cfg)
                current_bundle.items.append(bundle_to_evidence(diag_bundle, snapshot))

            t_phase = time.perf_counter()
            primary_bundle = build_diagnostic_bundle(snapshot, primary_cand, graph=graph, config=cfg)

            def service_bundle(svc: ServiceKey):
                return build_diagnostic_bundle(snapshot, svc, graph=graph, config=cfg)

            gateway = ScopedToolGateway(
                tool_registry
                or build_default_tool_registry(
                    prom_client=getattr(evidence_collector, "prom_client", None),
                    loki_client=getattr(evidence_collector, "loki_client", None),
                ),
                environment=snapshot.environment,
                graph=graph,
                bundle_builder=service_bundle,
                timeout_seconds=cfg.agent_tool_timeout_seconds,
            )
            investigation = await run_agentic_investigation(
                top_candidates=fusion_result.top_candidates,
                graph=graph,
                bundle_builder=service_bundle,
                provider=llm_provider,  # type: ignore[arg-type]
                gateway=gateway,
                config=cfg,
                trace_recorder=resolved_trace_recorder,
            )
            existing_ids = {item.id for item in current_bundle.items}
            current_bundle.items.extend(
                item for item in investigation.evidence_items if item.id not in existing_ids
            )
            memory = investigation.memory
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
                if "filtered" in flag:
                    aiops_gala_validation_failures_total.labels(validator="investigator_output").inc()
                if "timeout" in flag:
                    aiops_gala_stop_reason_total.labels(reason="timeout").inc()
                if "token_budget" in flag:
                    aiops_gala_stop_reason_total.labels(reason="budget_exhausted").inc()
                if flag in _AGENT_FAILURE_FLAGS:
                    aiops_gala_stop_reason_total.labels(reason=flag).inc()

            if not any(f in memory.quality_flags for f in ("investigation_timeout", "token_budget_exceeded")):
                aiops_gala_stop_reason_total.labels(reason="confidence_or_budget").inc()

            t_phase = time.perf_counter()
            analysis_result = await synthesize_result(
                memory=memory,
                primary_bundle=primary_bundle,
                provider=llm_provider,  # type: ignore[arg-type]
                config=cfg,
                top_candidates=fusion_result.top_candidates,
                runbook_evidence_ids=set(investigation.runbook_evidence_ids),
            )
            aiops_gala_phase_duration_seconds.labels(phase="synthesis").observe(time.perf_counter() - t_phase)
            analysis_result = analysis_result.model_copy(
                update={
                    "hypotheses": build_investigation_hypotheses(
                        top_candidates=fusion_result.top_candidates,
                        analysis_result=analysis_result,
                        memory=memory,
                    )
                }
            )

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
