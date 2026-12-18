"""Shared fixtures for GALA+ agentic investigator tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from k8s_incident_agent.agent.gala.bundles import build_diagnostic_bundle
from k8s_incident_agent.agent.gala.models import (
    DependencyGraph,
    DiagnosticBundle,
    EdgeObservation,
    FusionCandidate,
    IncidentSnapshot,
    ServiceKey,
)
from k8s_incident_agent.agent.tools.base import AgentTool, ToolRegistry, ToolResult
from k8s_incident_agent.rca.evidence import EvidenceItem
from k8s_incident_agent.rca.providers import StructuredCompletion


def key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def cand(name: str, rank: int = 1) -> FusionCandidate:
    return FusionCandidate(
        service=key(name),
        rank=rank,
        score=0.5,
        modality_agreement=1.0,
        mean_percentile=1.0,
        evidence_ids=(f"ev-metric-{name}",),
        confidence=0.5,
    )


def edge(caller: str, callee: str) -> EdgeObservation:
    return EdgeObservation(
        caller=key(caller),
        callee=key(callee),
        source="tempo",
        observed_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        call_count=10,
        error_count=0,
        latency_ms=(10.0,),
        evidence_ids=(f"ev-edge-{caller}-{callee}",),
        propagates_failure=False,
        causal_claim_allowed=True,
    )


def make_graph(*pairs: tuple[str, str]) -> DependencyGraph:
    edges = tuple(edge(a, b) for a, b in pairs)
    names = sorted({n for pair in pairs for n in pair})
    return DependencyGraph(
        nodes=tuple(key(n) for n in names),
        edges=edges,
        traversable_edges=edges,
        context_edges=(),
    )


def shared_geo_graph() -> DependencyGraph:
    """frontend -> geo, search -> geo, profile -> geo."""
    return make_graph(("frontend", "geo"), ("search", "geo"), ("profile", "geo"))


def chain_graph() -> DependencyGraph:
    """gateway -> frontend -> {geo, rate}."""
    return make_graph(("gateway", "frontend"), ("frontend", "geo"), ("frontend", "rate"))


def snapshot() -> IncidentSnapshot:
    return IncidentSnapshot(
        snapshot_id="snap-agentic-test",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 9, 50, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        metrics=(),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )


def bundle_builder(graph: DependencyGraph):
    snap = snapshot()

    def build(service: ServiceKey) -> DiagnosticBundle:
        return build_diagnostic_bundle(snap, service, graph=graph)

    return build


def evidence(eid: str, type_: str = "LOG") -> EvidenceItem:
    return EvidenceItem(
        id=eid,
        type=type_,
        query_template_id="test",
        parameters={},
        time_range={},
        checksum="checksum",
        redacted_excerpt="excerpt",
    )


class ServiceArgs(BaseModel):
    service: str
    environment: str = "prod"


class EchoLogsTool(AgentTool):
    """Read tool that echoes its args and returns one evidence item per call."""

    name = "query_loki_logs"
    description = "Fetch logs for a service."
    args_schema = ServiceArgs

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append(kwargs)
        return ToolResult(
            status="success",
            summary=f"3 error logs for {kwargs['service']}",
            data=kwargs,
            evidence_items=[evidence(f"ev-log-{kwargs['service']}")],
        )


class RunbookTool(AgentTool):
    name = "search_runbooks"
    description = "Search runbooks."
    args_schema = ServiceArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        return ToolResult(
            status="success",
            summary="1 runbook",
            evidence_items=[evidence("ev-runbook-restart", type_="RUNBOOK")],
        )


class ScaleTool(AgentTool):
    name = "scale_workload"
    description = "Scale a workload."
    args_schema = ServiceArgs
    mode = "write"

    async def execute(self, **kwargs: Any) -> ToolResult:
        raise AssertionError("write tools must never run")


class SlowTool(AgentTool):
    name = "query_traces"
    description = "Slow traces."
    args_schema = ServiceArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        await asyncio.sleep(1)
        return ToolResult(status="success", summary="late")


def registry(*tools: AgentTool) -> ToolRegistry:
    return ToolRegistry(list(tools))


def conclude(
    service: str,
    confidence: float,
    *,
    supporting: tuple[str, ...] = (),
    next_neighbors: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "kind": "conclude",
        "rationale": f"done {service}",
        "conclusion": {
            "service": service,
            "confidence": confidence,
            "evidence_summary": f"summary {service}",
            "causal_hypothesis": f"hypothesis {service}",
            "supporting_evidence_ids": list(supporting),
            "counter_evidence_ids": [],
            "missing_information": [],
            "next_neighbor_ids": list(next_neighbors),
        },
    }


def tool_call(name: str, **args: Any) -> dict[str, Any]:
    return {"kind": "call_tool", "rationale": f"call {name}", "tool_call": {"name": name, "args": args}}


def _service_from(messages: list[dict[str, str]]) -> str:
    for message in messages:
        for line in message.get("content", "").splitlines():
            if line.startswith("Service under investigation:"):
                return line.split(":", 1)[1].strip()
    return "unknown"


class ScriptedDecisionProvider:
    """Replays scripted decisions per focus service; concludes at default_confidence when the script runs out."""

    def __init__(
        self,
        script: dict[str, list[dict[str, Any]]] | None = None,
        *,
        default_confidence: float = 0.3,
        tokens: int = 10,
        delay_seconds: float = 0.0,
    ) -> None:
        self.script = {name: list(steps) for name, steps in (script or {}).items()}
        self.default_confidence = default_confidence
        self.tokens = tokens
        self.delay_seconds = delay_seconds
        self.calls: list[str] = []
        self.messages: list[list[dict[str, str]]] = []

    async def complete_structured(
        self,
        *,
        messages: list[dict[str, str]],
        response_model: type[Any],
        temperature: float,
        timeout_seconds: float,
    ) -> StructuredCompletion[Any]:
        await asyncio.sleep(self.delay_seconds)
        service = _service_from(messages)
        self.calls.append(service)
        self.messages.append(messages)
        queue = self.script.get(service) or []
        payload = queue.pop(0) if queue else conclude(service, self.default_confidence)
        return StructuredCompletion(
            value=response_model.model_validate(payload),
            input_tokens=self.tokens,
            output_tokens=self.tokens,
        )

    def prompt_text(self, call_index: int) -> str:
        return "\n".join(m["content"] for m in self.messages[call_index])
