"""Per-candidate ReAct investigator agent compiled as a LangGraph subgraph.

next_focus -> decide -> (call_tool) execute_tool -> decide ...
                     -> (conclude)  record_finding -> next_focus ...
                     -> (no usable decision) record_finding (inconclusive) -> next_focus ...

Every claimed focus leaves a finding in M: when the decision is unavailable (LLM error after
retries), the step limit is hit, or the token budget runs out, an inconclusive finding is recorded.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Optional, Sequence, TypedDict

from langgraph.graph import END, START, StateGraph

from k8s_incident_agent.rca.providers import StructuredLlmProvider
from k8s_incident_agent.rca.trace import TraceEventDraft, TraceEventKind, TraceEventStatus, TraceRecorder

from ..config import GalaConfig
from ..models import DependencyGraph, DiagnosticBundle, InvestigationFinding, ServiceKey
from .blackboard import InvestigationBlackboard, inconclusive_finding
from .prompts import build_decision_prompt
from .schemas import InvestigatorDecision
from .tool_gateway import INSPECT_BUNDLE_TOOL, ScopedToolGateway

TRACE_PHASE = "gala_agent"
_OBSERVATION_DATA_CHARS = 1_500
_OBSERVATION_SUMMARY_CHARS = 512


class InvestigatorAgentState(TypedDict, total=False):
    owner: str
    frontier: list[tuple[ServiceKey, int]]
    focus: Optional[ServiceKey]
    focus_depth: int
    bundle: Optional[DiagnosticBundle]
    neighbors: list[dict[str, str]]
    observations: list[dict[str, Any]]
    citable: list[str]
    step: int
    decision: Optional[InvestigatorDecision]
    # Set alongside decision=None: why the focus ends inconclusive, and the stop reason if the branch must halt.
    inconclusive_reason: Optional[str]
    halt_reason: Optional[str]
    stop_reason: str


def graph_neighbors(graph: DependencyGraph | None, service: ServiceKey) -> list[dict[str, str]]:
    """Callees first (dependency faults), then callers (load / bad input), deduplicated."""
    if graph is None:
        return []
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for direction, keys in (
        ("callee", graph.cause_neighbors(service, depth=1)),
        ("caller", graph.caller_neighbors(service)),
    ):
        for k in keys:
            if k.service_name not in seen and k != service:
                seen.add(k.service_name)
                result.append({"service": k.service_name, "direction": direction})
    return result


def _clip(data: Any) -> str:
    text = json.dumps(data, default=str) if data is not None else ""
    return text[:_OBSERVATION_DATA_CHARS]


def build_investigator_agent(
    *,
    provider: StructuredLlmProvider,
    gateway: ScopedToolGateway,
    blackboard: InvestigationBlackboard,
    graph: DependencyGraph | None,
    bundle_builder: Callable[[ServiceKey], DiagnosticBundle],
    config: GalaConfig,
    trace_recorder: TraceRecorder | None = None,
) -> Any:
    index = {k.service_name: k for k in (graph.nodes if graph else ())}
    tool_catalog = gateway.describe()

    def trace(draft: TraceEventDraft) -> None:
        if trace_recorder is not None:
            trace_recorder.record(draft)

    async def next_focus(state: InvestigatorAgentState) -> dict[str, Any]:
        frontier = list(state.get("frontier", []))
        while frontier:
            service, depth = frontier.pop(0)
            if blackboard.budget_exhausted:
                blackboard.flag("token_budget_exceeded")
                return {"frontier": [], "focus": None, "stop_reason": "token_budget_exceeded"}
            if not blackboard.claim(service, state["owner"]):
                continue
            bundle = bundle_builder(service)
            blackboard.add_evidence_ids(bundle.evidence_ids)
            return {
                "frontier": frontier,
                "focus": service,
                "focus_depth": depth,
                "bundle": bundle,
                "neighbors": graph_neighbors(graph, service),
                "observations": [],
                "citable": sorted(set(bundle.evidence_ids) | set(bundle.supporting_evidence_ids)),
                "step": 0,
                "decision": None,
            }
        return {"frontier": [], "focus": None, "stop_reason": state.get("stop_reason") or "frontier_exhausted"}

    def inconclusive(step: int, reason: str, *, halt: str | None = None) -> dict[str, Any]:
        """No usable decision: record_finding will leave an inconclusive finding for the focus."""
        return {"decision": None, "step": step, "inconclusive_reason": reason, "halt_reason": halt}

    async def decide(state: InvestigatorAgentState) -> dict[str, Any]:
        focus = state["focus"]
        step = state.get("step", 0) + 1
        if blackboard.budget_exhausted:
            blackboard.flag("token_budget_exceeded")
            return inconclusive(step, "token budget exhausted before a conclusion", halt="token_budget_exceeded")
        max_steps = config.agent_max_steps_per_service
        messages = build_decision_prompt(
            focus=focus,
            bundle=state["bundle"],
            neighbors=state.get("neighbors", []),
            observations=state.get("observations", []),
            memory_summary=blackboard.summary(),
            tools=tool_catalog,
            citable_evidence_ids=state.get("citable", []),
            step=step,
            max_steps=max_steps,
        )
        attempts = config.investigator_attempts
        completion = None
        for attempt in range(1, attempts + 1):
            try:
                completion = await asyncio.wait_for(
                    provider.complete_structured(
                        messages=messages,
                        response_model=InvestigatorDecision,
                        temperature=config.production_temperature,
                        timeout_seconds=config.llm_timeout_seconds,
                    ),
                    timeout=config.llm_timeout_seconds,
                )
                break
            except Exception as exc:
                trace(
                    TraceEventDraft(
                        phase=TRACE_PHASE,
                        kind=TraceEventKind.RATIONALE,
                        status=TraceEventStatus.FAILED,
                        rationale_summary=(
                            f"[{focus.service_name}] decision attempt {attempt}/{attempts} failed: {str(exc)[:200]}"
                        ),
                    )
                )
        if completion is None:
            blackboard.flag("agent_llm_error")
            return inconclusive(step, f"LLM decision unavailable after {attempts} attempts")
        blackboard.add_usage(completion.input_tokens, completion.output_tokens)
        decision: InvestigatorDecision = completion.value
        if decision.kind == "call_tool" and step >= max_steps:
            blackboard.flag("agent_step_limit_reached")
            return inconclusive(step, f"step limit of {max_steps} reached without a conclusion")
        trace(
            TraceEventDraft(
                phase=TRACE_PHASE,
                kind=TraceEventKind.RATIONALE,
                status=TraceEventStatus.COMPLETED,
                rationale_summary=f"[{focus.service_name}] {decision.rationale}"[:512],
            )
        )
        return {"decision": decision, "step": step, "inconclusive_reason": None, "halt_reason": None}

    def route_after_decide(state: InvestigatorAgentState) -> str:
        decision = state.get("decision")
        if decision is not None and decision.kind == "call_tool":
            return "execute_tool"
        # A conclusion, or (decision=None) an inconclusive finding: either way the focus leaves a finding in M.
        return "record_finding"

    async def execute_tool(state: InvestigatorAgentState) -> dict[str, Any]:
        call = state["decision"].tool_call
        focus = state["focus"]
        scope = {focus.service_name, *(n["service"] for n in state.get("neighbors", []))}
        result = await gateway.execute(call, focus=focus, scope=scope)
        blackboard.add_evidence(result.evidence_items)
        citable_new = [item.id for item in result.evidence_items if item.type != "RUNBOOK"]
        if call.name == INSPECT_BUNDLE_TOOL and isinstance(result.data, dict):
            bundle_ids = list(result.data.get("evidence_ids", []))
            blackboard.add_evidence_ids(bundle_ids)
            citable_new.extend(bundle_ids)
        observation = {
            "tool": call.name,
            "args": call.args,
            "status": result.status,
            "summary": result.summary[:_OBSERVATION_SUMMARY_CHARS],
            "evidence_ids": [item.id for item in result.evidence_items],
            "runbook_evidence_ids": [item.id for item in result.evidence_items if item.type == "RUNBOOK"],
            "data": _clip(result.data),
        }
        trace(
            TraceEventDraft(
                phase=TRACE_PHASE,
                kind=TraceEventKind.TOOL_ACTION,
                status=TraceEventStatus.COMPLETED if result.status != "error" else TraceEventStatus.FAILED,
                tool=call.name,
                args=dict(call.args),
                observation_summary=result.summary[:512],
                evidence_ids=[item.id for item in result.evidence_items],
            )
        )
        return {
            "observations": [*state.get("observations", []), observation],
            "citable": sorted(set(state.get("citable", [])) | set(citable_new)),
        }

    def conclude_focus(
        state: InvestigatorAgentState,
        finding: InvestigationFinding,
        *,
        inconclusive: bool = False,
        halt_reason: str | None = None,
    ) -> dict[str, Any]:
        """Record the focus finding in M, then halt the branch or enqueue the next neighbors."""
        focus = state["focus"]
        blackboard.record(finding)
        trace(
            TraceEventDraft(
                phase=TRACE_PHASE,
                kind=TraceEventKind.OBSERVATION,
                status=TraceEventStatus.COMPLETED,
                observation_summary=(
                    f"[{focus.service_name}] confidence={finding.confidence:.2f}: {finding.causal_hypothesis}"
                )[:512],
                evidence_ids=list(finding.supporting_evidence_ids),
            )
        )

        if halt_reason is not None:
            return {"frontier": [], "stop_reason": halt_reason}
        if not inconclusive and finding.confidence >= config.pruning_threshold:
            return {"frontier": [], "stop_reason": "confidence_reached"}

        frontier = list(state.get("frontier", []))
        depth = state.get("focus_depth", 0)
        if depth < config.graph_depth:
            queued = {k for k, _ in frontier}
            neighbor_names = [n["service"] for n in state.get("neighbors", [])]

            def fresh(names: Sequence[str]) -> list[ServiceKey]:
                keys = [index[n] for n in names if n in index]
                return [k for k in keys if k != focus and k not in queued and not blackboard.is_claimed(k)]

            # LLM picks first; topology order only when the LLM picked nothing still open.
            picks = fresh(finding.next_neighbor_ids) or fresh(neighbor_names)
            frontier.extend((k, depth + 1) for k in picks[: config.neighbor_batch_size])
        return {"frontier": frontier}

    async def record_finding(state: InvestigatorAgentState) -> dict[str, Any]:
        focus = state["focus"]
        decision = state.get("decision")
        if decision is None:
            reason = state.get("inconclusive_reason") or "no usable decision"
            return conclude_focus(
                state,
                inconclusive_finding(focus, reason),
                inconclusive=True,
                halt_reason=state.get("halt_reason"),
            )

        out = decision.conclusion
        citable = set(state.get("citable", []))
        neighbor_names = [n["service"] for n in state.get("neighbors", [])]

        supporting = [e for e in out.supporting_evidence_ids if e in citable]
        counter = [e for e in out.counter_evidence_ids if e in citable]
        chosen = [n for n in out.next_neighbor_ids if n in neighbor_names]
        if (
            len(supporting) != len(out.supporting_evidence_ids)
            or len(counter) != len(out.counter_evidence_ids)
            or len(chosen) != len(out.next_neighbor_ids)
        ):
            blackboard.flag("agent_output_filtered")

        finding = InvestigationFinding(
            service=focus,
            confidence=float(out.confidence),
            evidence_summary=out.evidence_summary,
            causal_hypothesis=out.causal_hypothesis,
            supporting_evidence_ids=tuple(supporting),
            counter_evidence_ids=tuple(counter),
            missing_information=tuple(out.missing_information),
            next_neighbor_ids=tuple(chosen),
        )
        return conclude_focus(state, finding)

    def route_after_next_focus(state: InvestigatorAgentState) -> str:
        return "decide" if state.get("focus") is not None else END

    builder = StateGraph(InvestigatorAgentState)
    builder.add_node("next_focus", next_focus)
    builder.add_node("decide", decide)
    builder.add_node("execute_tool", execute_tool)
    builder.add_node("record_finding", record_finding)
    builder.add_edge(START, "next_focus")
    builder.add_conditional_edges("next_focus", route_after_next_focus, ["decide", END])
    builder.add_conditional_edges("decide", route_after_decide, ["execute_tool", "record_finding"])
    builder.add_edge("execute_tool", "decide")
    builder.add_edge("record_finding", "next_focus")
    return builder.compile()
