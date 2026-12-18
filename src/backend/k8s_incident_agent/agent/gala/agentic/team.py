"""GALA+ investigation team: one investigator agent per top-k candidate, fanned out with LangGraph Send."""

from __future__ import annotations

import asyncio
import operator
from dataclasses import dataclass
from typing import Annotated, Any, Callable, Sequence, TypedDict

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from k8s_incident_agent.rca.evidence import EvidenceItem
from k8s_incident_agent.rca.providers import StructuredLlmProvider
from k8s_incident_agent.rca.trace import TraceRecorder

from ..config import GalaConfig
from ..models import DependencyGraph, DiagnosticBundle, FusionCandidate, InvestigationMemory, ServiceKey
from .agent_graph import build_investigator_agent
from .blackboard import InvestigationBlackboard
from .tool_gateway import ScopedToolGateway


class TeamState(TypedDict, total=False):
    candidates: list[FusionCandidate]
    branch_reports: Annotated[list[dict[str, Any]], operator.add]


class BranchState(TypedDict):
    candidate: FusionCandidate


@dataclass(frozen=True)
class AgenticInvestigationResult:
    memory: InvestigationMemory
    evidence_items: tuple[EvidenceItem, ...]
    runbook_evidence_ids: frozenset[str]
    branch_reports: tuple[dict[str, Any], ...]


async def run_agentic_investigation(
    *,
    top_candidates: Sequence[FusionCandidate],
    graph: DependencyGraph | None,
    bundle_builder: Callable[[ServiceKey], DiagnosticBundle],
    provider: StructuredLlmProvider,
    gateway: ScopedToolGateway,
    config: GalaConfig,
    trace_recorder: TraceRecorder | None = None,
) -> AgenticInvestigationResult:
    blackboard = InvestigationBlackboard(config)
    reports: list[dict[str, Any]] = []

    if top_candidates:
        agent = build_investigator_agent(
            provider=provider,
            gateway=gateway,
            blackboard=blackboard,
            graph=graph,
            bundle_builder=bundle_builder,
            config=config,
            trace_recorder=trace_recorder,
        )

        def dispatch(state: TeamState) -> dict[str, Any]:
            return {}

        def fan_out(state: TeamState) -> list[Send]:
            # Every candidate gets a branch; parallelism is capped by max_concurrency on ainvoke.
            return [Send("investigate_candidate", {"candidate": c}) for c in state["candidates"]]

        async def investigate_candidate(state: BranchState) -> dict[str, Any]:
            candidate = state["candidate"]
            owner = candidate.service.service_name
            try:
                final = await asyncio.wait_for(
                    agent.ainvoke(
                        {"owner": owner, "frontier": [(candidate.service, 0)]},
                        config={"recursion_limit": config.agent_recursion_limit},
                    ),
                    timeout=config.per_branch_timeout_seconds,
                )
                reason = final.get("stop_reason") or "frontier_exhausted"
            except asyncio.TimeoutError:
                blackboard.flag("investigation_timeout")
                blackboard.close_open_claims(owner, "branch timed out before a conclusion")
                reason = "timeout"
            except GraphRecursionError:
                blackboard.flag("agent_recursion_limit")
                blackboard.close_open_claims(owner, "branch hit the recursion limit before a conclusion")
                reason = "recursion_limit"
            except Exception:
                blackboard.flag("agent_error")
                blackboard.close_open_claims(owner, "branch failed before a conclusion")
                reason = "error"
            report = {"candidate": owner, "stop_reason": reason}
            # Kept outside graph state too, so a whole-run timeout still returns finished branches.
            reports.append(report)
            return {"branch_reports": [report]}

        team = StateGraph(TeamState)
        team.add_node("dispatch", dispatch)
        team.add_node("investigate_candidate", investigate_candidate)
        team.add_edge(START, "dispatch")
        team.add_conditional_edges("dispatch", fan_out, ["investigate_candidate"])
        team.add_edge("investigate_candidate", END)
        compiled = team.compile()

        try:
            await asyncio.wait_for(
                compiled.ainvoke(
                    {"candidates": list(top_candidates), "branch_reports": []},
                    config={"max_concurrency": config.agent_concurrency},
                ),
                timeout=config.whole_run_timeout_seconds,
            )
        except asyncio.TimeoutError:
            blackboard.flag("investigation_timeout")
            # Cancelled branches never reach their except handlers; close their claims here.
            for candidate in top_candidates:
                blackboard.close_open_claims(
                    candidate.service.service_name, "investigation run timed out before a conclusion"
                )

    for candidate in top_candidates:
        blackboard.add_evidence_ids(candidate.evidence_ids)

    return AgenticInvestigationResult(
        memory=blackboard.to_memory(),
        evidence_items=tuple(blackboard.evidence_items),
        runbook_evidence_ids=frozenset(blackboard.runbook_evidence_ids),
        branch_reports=tuple(reports),
    )
