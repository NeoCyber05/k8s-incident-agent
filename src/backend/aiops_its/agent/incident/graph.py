"""LangGraph production RCA graph.

This is a compatibility-friendly graph skeleton: the existing RcaService
continues to own persistence and notification side effects, while this graph
owns investigation state, specialist joins and evidence-citation validation.
All provider calls remain read-only; no shell, kubectl or mutation tool is
exposed to an agent node.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

try:
    from langgraph.graph import END, START, StateGraph
except ImportError:  # pragma: no cover - exercised only in minimal installs
    END = START = StateGraph = None  # type: ignore[assignment]

from aiops_its.agent.incident.state import IncidentGraphState
from aiops_its.agent.shared.contracts import AgentFinding
from aiops_its.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem
from aiops_its.rca.providers import LlmProvider
from aiops_its.rca.schemas import RcaAnalysisResult


def _context_payload(context: Any) -> dict[str, Any]:
    return {
        "application_id": context.application_id,
        "service_id": context.service_id,
        "environment": context.environment,
        "kind": context.kind,
        "dependencies": list(context.dependencies),
        "metric_bindings": {
            family: list(template_ids)
            for family, template_ids in getattr(context, "metric_bindings", {}).items()
        },
        "resolution_rule": context.resolution_rule,
        "resolution_confidence": context.resolution_confidence,
        "metadata": dict(context.metadata),
    }


def _finding_for_items(agent: str, items: list[EvidenceItem]) -> dict[str, Any]:
    evidence_ids = tuple(item.id for item in items)
    if not items:
        return AgentFinding(
            agent=agent,
            summary="No usable evidence was returned for this signal branch.",
            limitations=("source_empty",),
        ).as_dict()

    source_types = ", ".join(sorted({item.type for item in items}))
    return AgentFinding(
        agent=agent,
        summary=f"{len(items)} {source_types} evidence item(s) available for specialist analysis.",
        evidence_ids=evidence_ids,
        confidence=0.5,
        attributes={"query_template_ids": sorted({item.query_template_id for item in items})},
    ).as_dict()


def build_incident_graph(
    evidence_collector: EvidenceCollector,
    llm_provider: LlmProvider,
    *,
    checkpointer: Optional[Any] = None,
    max_synthesis_attempts: int = 2,
) -> Any:
    """Compile the production graph with injectable evidence/LLM adapters.

    The checkpointer is optional for the local MVP. A PostgreSQL checkpointer
    can be passed by the worker later without changing node contracts.
    """
    if StateGraph is None:
        raise RuntimeError(
            "LangGraph is not installed. Install the backend project dependencies "
            "before compiling the production RCA graph."
        )
    if max_synthesis_attempts < 1:
        raise ValueError("max_synthesis_attempts must be positive")

    graph = StateGraph(IncidentGraphState)

    def resolve_context(state: IncidentGraphState) -> dict[str, Any]:
        alert = state["alert"]
        context = evidence_collector.service_registry.resolve(
            alert.service,
            environment=alert.environment,
            labels=alert.labels,
        )
        return {
            "service_context": _context_payload(context),
            "status": "context_resolved",
        }

    async def collect_evidence(state: IncidentGraphState) -> dict[str, Any]:
        # RcaService may persist a freshly collected bundle before invoking
        # the graph. Reusing it keeps evidence collection idempotent and
        # avoids querying Prometheus/Loki twice on the opt-in path.
        if state.get("bundle") is not None:
            bundle: EvidenceBundle = state["bundle"]
            return {
                "unavailable_sources": list(bundle.unavailable_sources),
                "status": "evidence_reused",
            }
        bundle = await evidence_collector.collect(state["alert"])
        return {
            "bundle": bundle,
            "unavailable_sources": list(bundle.unavailable_sources),
            "status": "evidence_collected",
        }

    def route_after_collection(state: IncidentGraphState) -> str:
        bundle: EvidenceBundle = state.get("bundle")
        return "metric_investigator" if bundle and bundle.items else "finalize"

    def metric_investigator(state: IncidentGraphState) -> dict[str, Any]:
        bundle: EvidenceBundle = state["bundle"]
        findings = list(state.get("findings", []))
        findings.append(_finding_for_items("metric_investigator", [item for item in bundle.items if item.type == "METRIC"]))
        return {"findings": findings, "status": "metric_investigated"}

    def log_investigator(state: IncidentGraphState) -> dict[str, Any]:
        bundle: EvidenceBundle = state["bundle"]
        findings = list(state.get("findings", []))
        findings.append(_finding_for_items("log_investigator", [item for item in bundle.items if item.type == "LOG"]))
        return {"findings": findings, "status": "log_investigated"}

    async def synthesize(state: IncidentGraphState) -> dict[str, Any]:
        attempt = int(state.get("analysis_attempt", 0)) + 1
        try:
            result = await llm_provider.analyze(
                state["alert"],
                state["bundle"],
                feedback=state.get("validation_error"),
            )
        except Exception as exc:
            return {
                "analysis_attempt": attempt,
                "error": str(exc)[:512] or "LLM_ANALYSIS_FAILED",
                "status": "failed",
            }
        return {
            "analysis_result": result,
            "analysis_attempt": attempt,
            "validation_error": None,
            "error": None,
            "status": "synthesized",
        }

    def validate_citations(state: IncidentGraphState) -> dict[str, Any]:
        result: Optional[RcaAnalysisResult] = state.get("analysis_result")
        bundle: EvidenceBundle = state["bundle"]
        available = {item.id for item in bundle.items}
        invalid: list[str] = []
        if result is not None:
            for cause in result.root_causes:
                invalid.extend(evidence_id for evidence_id in cause.evidence_ids if evidence_id not in available)
        if invalid:
            return {
                "validation_error": (
                    f"Unknown cited evidence IDs: {sorted(set(invalid))}. "
                    f"Allowed IDs: {sorted(available)}"
                ),
                "status": "citation_validation_failed",
            }
        return {"validation_error": None, "status": "citations_validated"}

    def route_after_validation(state: IncidentGraphState) -> str:
        if state.get("validation_error") and int(state.get("analysis_attempt", 0)) < max_synthesis_attempts:
            return "synthesize"
        return "finalize"

    def finalize(state: IncidentGraphState) -> dict[str, Any]:
        bundle: Optional[EvidenceBundle] = state.get("bundle")
        if not bundle or not bundle.items:
            return {"status": "insufficient_data"}
        if state.get("error"):
            return {"status": "failed", "error": state["error"]}
        if state.get("validation_error"):
            return {"status": "failed", "error": state["validation_error"]}
        return {"status": "completed"}

    graph.add_node("resolve_context", resolve_context)
    graph.add_node("collect_evidence", collect_evidence)
    graph.add_node("metric_investigator", metric_investigator)
    graph.add_node("log_investigator", log_investigator)
    graph.add_node("synthesize", synthesize)
    graph.add_node("validate_citations", validate_citations)
    graph.add_node("finalize", finalize)

    graph.add_edge(START, "resolve_context")
    graph.add_edge("resolve_context", "collect_evidence")
    graph.add_conditional_edges(
        "collect_evidence",
        route_after_collection,
        {"metric_investigator": "metric_investigator", "finalize": "finalize"},
    )
    graph.add_edge("metric_investigator", "log_investigator")
    graph.add_edge("log_investigator", "synthesize")
    graph.add_edge("synthesize", "validate_citations")
    graph.add_conditional_edges(
        "validate_citations",
        route_after_validation,
        {"synthesize": "synthesize", "finalize": "finalize"},
    )
    graph.add_edge("finalize", END)

    compile_kwargs = {"checkpointer": checkpointer} if checkpointer is not None else {}
    return graph.compile(**compile_kwargs)


async def run_incident_graph(
    alert: Any,
    evidence_collector: EvidenceCollector,
    llm_provider: LlmProvider,
    *,
    run_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    bundle: Optional[EvidenceBundle] = None,
    checkpointer: Optional[Any] = None,
    max_synthesis_attempts: int = 2,
) -> IncidentGraphState:
    """Invoke a compiled graph with a stable business/checkpoint identity."""
    graph = build_incident_graph(
        evidence_collector,
        llm_provider,
        checkpointer=checkpointer,
        max_synthesis_attempts=max_synthesis_attempts,
    )
    initial: IncidentGraphState = {
        "alert": alert,
        "run_id": run_id or getattr(alert, "id", "unknown-run"),
        "thread_id": thread_id or run_id or getattr(alert, "id", "unknown-thread"),
        "runtime_mode": "production",
        "findings": [],
        "analysis_attempt": 0,
    }
    if bundle is not None:
        initial["bundle"] = bundle
    config = {"configurable": {"thread_id": initial["thread_id"]}}
    return await graph.ainvoke(initial, config=config if checkpointer is not None else None)
