"""LangGraph production RCA graph with ReAct investigation loop.

Implements DEVOPS_AI_AGENT_SYNTHESIS principles:
- ReAct Loop: Reason -> Act (Tool Call) -> Observe -> Synthesize
- Standardized Tools Layer (Prometheus, Loki, Runbook Search)
- Grounded citations and verification
- Full backward compatibility with existing RcaService and test doubles.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Optional

try:
    from langgraph.graph import END, START, StateGraph
except ImportError:  # pragma: no cover - exercised only in minimal installs
    END = START = StateGraph = None  # type: ignore[assignment]

from aiops_its.agent.incident.state import IncidentGraphState
from aiops_its.agent.shared.contracts import AgentFinding
from aiops_its.agent.tools import ToolRegistry, build_default_tool_registry
from aiops_its.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem
from aiops_its.rca.providers import LlmProvider
from aiops_its.rca.schemas import RcaAnalysisResult
from aiops_its.rca.trace import (
    TraceEventDraft,
    TraceEventKind,
    TraceEventStatus,
    TraceRecorder,
)

ITS_UPSTREAM_TOOL = "locate_its_upstream_failure"

# Alert label keys naming an ITS topology node, most specific first.
_ITS_NODE_LABEL_KEYS = ("device_id", "switch_id", "uplink_id", "cabinet_id")

# Runbook keywords for the kind of node that turned out to be Patient-0.
_ITS_RUNBOOK_QUERY_BY_KIND = {
    "cabinet": "ITSCabinetPowerFailure cabinet power UPS",
    "uplink": "ITSUplinkDown uplink fiber switch",
    "switch": "ITSSwitchDown switch uplink",
    "device": "ITSCameraOffline device offline PoE",
}


def is_its_alert(alert: Any) -> bool:
    """ITS field alerts carry ``domain``/``subsystem: its`` or an ``ITS*`` name."""
    labels = getattr(alert, "labels", None) or {}
    if any(str(labels.get(key, "")).strip().lower() == "its" for key in ("domain", "subsystem")):
        return True
    return str(getattr(alert, "alert_name", "") or "").upper().startswith("ITS")


def its_alert_node(alert: Any) -> str | None:
    """Topology node an ITS alert names; None for non-field alerts such as ITSCollectorDown."""
    labels = getattr(alert, "labels", None) or {}
    candidates = [str(labels.get(key) or "").strip() for key in _ITS_NODE_LABEL_KEYS]
    candidates.append(str(getattr(alert, "service", "") or "").strip())
    try:
        from aiops_its.its.topology import load_configured_topology

        topology = load_configured_topology()
    except Exception:  # pragma: no cover - missing or invalid topology file
        return next((candidate for candidate in candidates if candidate), None)
    return next((candidate for candidate in candidates if candidate in topology), None)


def _its_runbook_query(alert: Any, upstream: dict[str, Any] | None) -> str:
    suspected = (upstream or {}).get("suspected_root") or {}
    root_kind = (upstream or {}).get("root_kind")
    if suspected and root_kind in _ITS_RUNBOOK_QUERY_BY_KIND:
        return f"{_ITS_RUNBOOK_QUERY_BY_KIND[root_kind]} {suspected.get('reason', '')}".strip()
    return f"{alert.alert_name} {alert.service}"


def _record_trace(state: IncidentGraphState, draft: TraceEventDraft) -> None:
    recorder = state.get("trace_recorder")
    if recorder is not None:
        recorder.record(draft)


def _safe_tool_summary(status: str, summary: Any) -> str:
    if status == "error":
        return "Tool execution failed; no usable evidence was added."
    if status == "empty":
        return "Tool returned no usable evidence for the operational check."
    from aiops_its.rca.evidence import redact_sensitive_text

    return redact_sensitive_text(str(summary or "Tool execution completed."))[:512]


def _collector_accepts_trace_sink(collector: Any) -> bool:
    try:
        parameters = inspect.signature(collector.collect).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        parameter.name == "trace_sink"
        or parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )


def _context_payload(context: Any) -> dict[str, Any]:
    return {
        "application_id": getattr(context, "application_id", "unknown-app"),
        "service_id": getattr(context, "service_id", "unknown-service"),
        "environment": getattr(context, "environment", "prod"),
        "kind": getattr(context, "kind", "api"),
        "dependencies": list(getattr(context, "dependencies", ())),
        "metric_bindings": {
            family: list(template_ids)
            for family, template_ids in getattr(context, "metric_bindings", {}).items()
        },
        "resolution_rule": getattr(context, "resolution_rule", "direct"),
        "resolution_confidence": getattr(context, "resolution_confidence", 1.0),
        "metadata": dict(getattr(context, "metadata", {})),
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
    tool_registry: Optional[ToolRegistry] = None,
    checkpointer: Optional[Any] = None,
    max_synthesis_attempts: int = 2,
    max_investigation_iterations: int = 5,
) -> Any:
    """Compile the production graph with ReAct loop and injectable adapters."""
    if StateGraph is None:
        raise RuntimeError(
            "LangGraph is not installed. Install the backend project dependencies "
            "before compiling the production RCA graph."
        )
    if max_synthesis_attempts < 1:
        raise ValueError("max_synthesis_attempts must be positive")
    if max_investigation_iterations < 1:
        raise ValueError("max_investigation_iterations must be positive")

    resolved_tool_registry = tool_registry or build_default_tool_registry(
        prom_client=getattr(evidence_collector, "prom_client", None),
        loki_client=getattr(evidence_collector, "loki_client", None),
    )

    graph = StateGraph(IncidentGraphState)

    def resolve_context(state: IncidentGraphState) -> dict[str, Any]:
        alert = state["alert"]
        registry = getattr(evidence_collector, "service_registry", None)
        if registry and hasattr(registry, "resolve"):
            context = registry.resolve(
                alert.service,
                environment=alert.environment,
                labels=alert.labels,
            )
            payload = _context_payload(context)
        else:
            payload = {
                "application_id": getattr(alert, "service", "unknown-app"),
                "service_id": getattr(alert, "service", "unknown-service"),
                "environment": getattr(alert, "environment", "prod"),
                "kind": "api",
                "dependencies": [],
                "metric_bindings": {},
                "resolution_rule": "default",
                "resolution_confidence": 1.0,
                "metadata": {},
            }
        return {
            "service_context": payload,
            "status": "context_resolved",
        }

    async def prepare_investigation(state: IncidentGraphState) -> dict[str, Any]:
        # Reuse existing bundle if already collected, else invoke evidence collector
        bundle: Optional[EvidenceBundle] = state.get("bundle")
        if bundle is None:
            recorder = state.get("trace_recorder")
            if recorder is not None and _collector_accepts_trace_sink(evidence_collector):
                bundle = await evidence_collector.collect(
                    state["alert"],
                    trace_sink=recorder.record,
                )
            else:
                bundle = await evidence_collector.collect(state["alert"])

        findings = list(state.get("findings", []))
        # Seed initial specialist findings for pre-collected metric and log items
        metric_items = [item for item in bundle.items if item.type == "METRIC"]
        if metric_items:
            findings.append(_finding_for_items("metric_investigator", metric_items))
        log_items = [item for item in bundle.items if item.type == "LOG"]
        if log_items:
            findings.append(_finding_for_items("log_investigator", log_items))

        return {
            "bundle": bundle,
            "unavailable_sources": list(bundle.unavailable_sources),
            "findings": findings,
            "iteration": 0,
            "max_iterations": max_investigation_iterations,
            "pending_tool_calls": [],
            "agent_thoughts": [],
            "executed_tools": [],
            "its_upstream": None,
            "status": "investigation_prepared",
        }

    def investigate_reasoning(state: IncidentGraphState) -> dict[str, Any]:
        """Reasoner node: determines whether to call additional tools (e.g. search_runbooks)."""
        bundle: EvidenceBundle = state.get("bundle")
        iteration = int(state.get("iteration", 0))
        max_iter = int(state.get("max_iterations", max_investigation_iterations))
        thoughts = list(state.get("agent_thoughts", []))
        pending_calls: list[dict[str, Any]] = []

        # If no items collected at all, we cannot reason further
        if not bundle or not bundle.items:
            thoughts.append("No telemetry evidence found. Ending investigation early.")
            _record_trace(
                state,
                TraceEventDraft(
                    phase="investigation",
                    kind=TraceEventKind.RATIONALE,
                    status=TraceEventStatus.COMPLETED,
                    rationale_summary=(
                        "No telemetry observations were available, so no additional "
                        "tool check can be grounded."
                    ),
                ),
            )
            return {
                "pending_tool_calls": [],
                "agent_thoughts": thoughts,
                "status": "reasoning_completed",
            }

        alert = state["alert"]
        executed = set(state.get("executed_tools", []))
        # Check if we have already retrieved runbook knowledge
        has_runbook = any(item.type == "RUNBOOK" for item in bundle.items)

        # ITS field alert: trace the topology upstream to find Patient-0 before
        # anything else, so a symptom device is never blamed for a cabinet,
        # switch or uplink fault. The runbook search then targets Patient-0.
        its_node = its_alert_node(alert) if is_its_alert(alert) else None
        its_pending = bool(
            its_node
            and ITS_UPSTREAM_TOOL not in executed
            and resolved_tool_registry.get(ITS_UPSTREAM_TOOL)
        )
        if its_pending:
            pending_calls.append({"tool": ITS_UPSTREAM_TOOL, "args": {"node_id": its_node}})
            thoughts.append(
                f"Step {iteration + 1}: ITS field alert on {its_node}; tracing topology upstream "
                "(switch, cabinet power, uplink) to find Patient-0..."
            )
            _record_trace(
                state,
                TraceEventDraft(
                    phase="investigation",
                    kind=TraceEventKind.RATIONALE,
                    status=TraceEventStatus.COMPLETED,
                    rationale_summary=(
                        f"ITS field alert on {its_node}: locate the most upstream failed dependency "
                        "before attributing the fault to the alerting device."
                    ),
                ),
            )
        elif its_node and ITS_UPSTREAM_TOOL in executed:
            upstream = state.get("its_upstream") or {}
            suspected = upstream.get("suspected_root")
            if suspected and "search_runbooks" not in executed:
                role = (
                    "the alerting node itself"
                    if suspected.get("node_id") == its_node
                    else f"upstream of {its_node}, which is only a symptom"
                )
                thoughts.append(
                    f"Patient-0 is {suspected.get('node_id')} ({suspected.get('reason')}), {role}; "
                    f"{len((upstream.get('blast_radius') or {}).get('devices', []))} device(s) in the blast radius."
                )

        if (
            not its_pending
            and not has_runbook
            and "search_runbooks" not in executed
            and resolved_tool_registry.get("search_runbooks")
        ):
            query_terms = (
                _its_runbook_query(alert, state.get("its_upstream"))
                if its_node
                else f"{alert.alert_name} {alert.service}"
            )
            pending_calls.append(
                {
                    "tool": "search_runbooks",
                    "args": {"query": query_terms, "service": alert.service},
                }
            )
            thoughts.append(f"Step {iteration + 1}: Searching runbook knowledge for '{query_terms}'...")
            _record_trace(
                state,
                TraceEventDraft(
                    phase="investigation",
                    kind=TraceEventKind.RATIONALE,
                    status=TraceEventStatus.COMPLETED,
                    rationale_summary=(
                        "Check runbook guidance for the active alert and affected service "
                        "before synthesis."
                    ),
                ),
            )

        if not pending_calls or iteration >= max_iter:
            thoughts.append("Investigation complete. Sufficient evidence gathered for synthesis.")
            _record_trace(
                state,
                TraceEventDraft(
                    phase="investigation",
                    kind=TraceEventKind.RATIONALE,
                    status=TraceEventStatus.COMPLETED,
                    rationale_summary=(
                        "The collected operational checks are ready for grounded synthesis."
                    ),
                ),
            )

        return {
            "pending_tool_calls": pending_calls,
            "agent_thoughts": thoughts,
            "status": "reasoning_completed",
        }

    def route_investigation(state: IncidentGraphState) -> str:
        bundle: Optional[EvidenceBundle] = state.get("bundle")
        if not bundle or not bundle.items:
            return "finalize"
        pending = state.get("pending_tool_calls", [])
        iteration = int(state.get("iteration", 0))
        max_iter = int(state.get("max_iterations", max_investigation_iterations))
        if pending and iteration < max_iter:
            return "execute_tools"
        return "synthesize"

    async def execute_tools(state: IncidentGraphState) -> dict[str, Any]:
        """Tool execution node: executes pending tool calls and incorporates evidence."""
        bundle: EvidenceBundle = state["bundle"]
        findings = list(state.get("findings", []))
        pending_calls = state.get("pending_tool_calls", [])
        iteration = int(state.get("iteration", 0))

        existing_ids = {item.id for item in bundle.items}
        executed = list(state.get("executed_tools", []))
        its_upstream = state.get("its_upstream")

        for call in pending_calls:
            tool_name = call["tool"]
            args = call.get("args", {})
            executed.append(tool_name)
            _record_trace(
                state,
                TraceEventDraft(
                    phase="investigation",
                    kind=TraceEventKind.TOOL_ACTION,
                    status=TraceEventStatus.RUNNING,
                    tool=tool_name,
                    args=args,
                ),
            )
            result = await resolved_tool_registry.execute(tool_name, **args)

            result_status = {
                "success": TraceEventStatus.COMPLETED,
                "empty": TraceEventStatus.UNAVAILABLE,
                "error": TraceEventStatus.FAILED,
            }.get(result.status, TraceEventStatus.FAILED)
            _record_trace(
                state,
                TraceEventDraft(
                    phase="investigation",
                    kind=TraceEventKind.OBSERVATION,
                    status=result_status,
                    tool=tool_name,
                    observation_summary=_safe_tool_summary(result.status, result.summary),
                    evidence_ids=[item.id for item in result.evidence_items],
                ),
            )

            if tool_name == ITS_UPSTREAM_TOOL and result.status == "success":
                its_upstream = {
                    key: (result.data or {}).get(key)
                    for key in (
                        "node_id",
                        "suspected_root",
                        "root_kind",
                        "remote_remediation_applicable",
                        "healthy_upstream",
                        "blast_radius",
                    )
                }

            if result.evidence_items:
                for item in result.evidence_items:
                    if item.id in existing_ids:
                        # The tool re-reads live state; keep the freshest copy.
                        bundle.items = [item if existing.id == item.id else existing for existing in bundle.items]
                    else:
                        bundle.items.append(item)
                        existing_ids.add(item.id)

                findings.append(
                    AgentFinding(
                        agent=tool_name,
                        summary=result.summary,
                        evidence_ids=tuple(item.id for item in result.evidence_items),
                        confidence=0.8,
                        attributes={"tool_args": args},
                    ).as_dict()
                )

        return {
            "bundle": bundle,
            "findings": findings,
            "pending_tool_calls": [],
            "executed_tools": executed,
            "its_upstream": its_upstream,
            "iteration": iteration + 1,
            "status": "tools_executed",
        }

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
    graph.add_node("prepare_investigation", prepare_investigation)
    graph.add_node("investigate_reasoning", investigate_reasoning)
    graph.add_node("execute_tools", execute_tools)
    graph.add_node("synthesize", synthesize)
    graph.add_node("validate_citations", validate_citations)
    graph.add_node("finalize", finalize)

    graph.add_edge(START, "resolve_context")
    graph.add_edge("resolve_context", "prepare_investigation")
    graph.add_edge("prepare_investigation", "investigate_reasoning")

    graph.add_conditional_edges(
        "investigate_reasoning",
        route_investigation,
        {
            "execute_tools": "execute_tools",
            "synthesize": "synthesize",
            "finalize": "finalize",
        },
    )
    graph.add_edge("execute_tools", "investigate_reasoning")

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
    tool_registry: Optional[ToolRegistry] = None,
    run_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    bundle: Optional[EvidenceBundle] = None,
    checkpointer: Optional[Any] = None,
    max_synthesis_attempts: int = 2,
    max_investigation_iterations: int = 5,
    trace_recorder: Optional[TraceRecorder] = None,
) -> IncidentGraphState:
    """Invoke a compiled graph with a stable business/checkpoint identity."""
    graph = build_incident_graph(
        evidence_collector,
        llm_provider,
        tool_registry=tool_registry,
        checkpointer=checkpointer,
        max_synthesis_attempts=max_synthesis_attempts,
        max_investigation_iterations=max_investigation_iterations,
    )
    resolved_trace_recorder = trace_recorder or TraceRecorder()
    initial: IncidentGraphState = {
        "alert": alert,
        "run_id": run_id or getattr(alert, "id", "unknown-run"),
        "thread_id": thread_id or run_id or getattr(alert, "id", "unknown-thread"),
        "runtime_mode": "production",
        "findings": [],
        "analysis_attempt": 0,
        "iteration": 0,
        "max_iterations": max_investigation_iterations,
        "pending_tool_calls": [],
        "agent_thoughts": [],
        "trace_recorder": resolved_trace_recorder,
        "trace_events": resolved_trace_recorder.events,
    }
    if bundle is not None:
        initial["bundle"] = bundle
    config = {"configurable": {"thread_id": initial["thread_id"]}}
    return await graph.ainvoke(initial, config=config if checkpointer is not None else None)
