"""One investigator agent: ReAct loop over a branch of the dependency graph."""

from __future__ import annotations

from k8s_incident_agent.agent.gala.agentic.agent_graph import build_investigator_agent
from k8s_incident_agent.agent.gala.agentic.blackboard import InvestigationBlackboard
from k8s_incident_agent.agent.gala.agentic.tool_gateway import ScopedToolGateway
from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import InvestigationFinding
from k8s_incident_agent.rca.trace import TraceRecorder
from tests.unit.agent.gala.agentic_helpers import (
    EchoLogsTool,
    RunbookTool,
    ScriptedDecisionProvider,
    _service_from,
    bundle_builder,
    chain_graph,
    conclude,
    key,
    registry,
    tool_call,
)


async def _run(provider, *, config=None, board=None, tools=None, recorder=None):
    graph = chain_graph()
    cfg = config or GalaConfig()
    board = board or InvestigationBlackboard(cfg)
    build = bundle_builder(graph)
    gateway = ScopedToolGateway(
        registry(*(tools if tools is not None else [EchoLogsTool()])),
        environment="benchmark",
        graph=graph,
        bundle_builder=build,
    )
    agent = build_investigator_agent(
        provider=provider,
        gateway=gateway,
        blackboard=board,
        graph=graph,
        bundle_builder=build,
        config=cfg,
        trace_recorder=recorder,
    )
    final = await agent.ainvoke(
        {"owner": "frontend", "frontier": [(key("frontend"), 0)]},
        config={"recursion_limit": cfg.agent_recursion_limit},
    )
    return final, board.to_memory()


async def test_agent_calls_tool_then_concludes_citing_tool_evidence() -> None:
    provider = ScriptedDecisionProvider(
        {
            "frontend": [
                tool_call("query_loki_logs", service="frontend"),
                conclude("frontend", 0.9, supporting=("ev-log-frontend",)),
            ]
        }
    )
    final, memory = await _run(provider)
    assert provider.calls == ["frontend", "frontend"]
    assert "3 error logs for frontend" in provider.prompt_text(1)
    assert memory.findings[0].supporting_evidence_ids == ("ev-log-frontend",)
    assert final["stop_reason"] == "confidence_reached"


async def test_high_confidence_stops_branch() -> None:
    provider = ScriptedDecisionProvider({"frontend": [conclude("frontend", 0.9)]})
    _, memory = await _run(provider)
    assert provider.calls == ["frontend"]
    assert [f.service.service_name for f in memory.findings] == ["frontend"]


async def test_low_confidence_expands_to_llm_chosen_caller() -> None:
    provider = ScriptedDecisionProvider(
        {
            "frontend": [conclude("frontend", 0.2, next_neighbors=("gateway",))],
            "gateway": [conclude("gateway", 0.9)],
        }
    )
    await _run(provider)
    assert provider.calls == ["frontend", "gateway"]


async def test_llm_neighbor_priority_order_is_kept() -> None:
    provider = ScriptedDecisionProvider(
        {"frontend": [conclude("frontend", 0.2, next_neighbors=("rate", "geo"))]},
        default_confidence=0.9,
    )
    await _run(provider, config=GalaConfig(neighbor_batch_size=1))
    assert provider.calls == ["frontend", "rate"]


async def test_no_choice_falls_back_to_topology_callees_first() -> None:
    # Neighbors stay below θ so the branch keeps going: a finding ≥ θ ends the branch,
    # which would drop the rest of the batch. geo/rate add nothing (frontend is claimed).
    provider = ScriptedDecisionProvider({"frontend": [conclude("frontend", 0.2)]}, default_confidence=0.3)
    await _run(provider, config=GalaConfig(neighbor_batch_size=2))
    assert provider.calls == ["frontend", "geo", "rate"]


async def test_depth_limit_stops_expansion() -> None:
    provider = ScriptedDecisionProvider(default_confidence=0.1)
    await _run(provider, config=GalaConfig(graph_depth=0))
    assert provider.calls == ["frontend"]


async def test_hallucinated_citations_and_neighbors_are_filtered() -> None:
    provider = ScriptedDecisionProvider(
        {"frontend": [conclude("frontend", 0.9, supporting=("ev-made-up",), next_neighbors=("payments",))]}
    )
    _, memory = await _run(provider)
    finding = memory.findings[0]
    assert finding.supporting_evidence_ids == ()
    assert finding.next_neighbor_ids == ()
    assert "agent_output_filtered" in memory.quality_flags


async def test_runbook_evidence_is_not_citable() -> None:
    provider = ScriptedDecisionProvider(
        {
            "frontend": [
                tool_call("search_runbooks", service="frontend"),
                conclude("frontend", 0.9, supporting=("ev-runbook-restart",)),
            ]
        }
    )
    _, memory = await _run(provider, tools=[RunbookTool()])
    assert memory.findings[0].supporting_evidence_ids == ()


async def test_out_of_scope_tool_call_becomes_observation() -> None:
    provider = ScriptedDecisionProvider(
        {
            "frontend": [
                tool_call("query_loki_logs", service="payments"),
                conclude("frontend", 0.9),
            ]
        }
    )
    _, memory = await _run(provider)
    assert "outside the investigation scope" in provider.prompt_text(1)
    assert len(memory.findings) == 1


def _assert_inconclusive(finding, service: str) -> None:
    assert finding.service == key(service)
    assert finding.confidence == 0.0
    assert finding.causal_hypothesis.startswith("Inconclusive")
    assert finding.supporting_evidence_ids == ()
    assert finding.next_neighbor_ids == ()
    assert len(finding.missing_information) == 1


async def test_step_limit_records_inconclusive_finding() -> None:
    provider = ScriptedDecisionProvider(
        {"frontend": [tool_call("query_loki_logs", service="frontend")] * 5}
    )
    _, memory = await _run(provider, config=GalaConfig(agent_max_steps_per_service=2, graph_depth=0))
    assert provider.calls == ["frontend", "frontend"]
    [finding] = memory.findings
    _assert_inconclusive(finding, "frontend")
    assert "agent_step_limit_reached" in memory.quality_flags


async def test_step_limit_inconclusive_expands_in_topology_order() -> None:
    provider = ScriptedDecisionProvider(
        {"frontend": [tool_call("query_loki_logs", service="frontend")] * 5}, default_confidence=0.3
    )
    await _run(provider, config=GalaConfig(agent_max_steps_per_service=2, graph_depth=1, neighbor_batch_size=2))
    assert provider.calls == ["frontend", "frontend", "geo", "rate"]


async def test_prompt_reads_live_shared_memory() -> None:
    board = InvestigationBlackboard(GalaConfig())
    board.record(
        InvestigationFinding(
            service=key("geo"),
            confidence=0.4,
            evidence_summary="geo pool",
            causal_hypothesis="geo connection pool exhausted",
        )
    )
    provider = ScriptedDecisionProvider({"frontend": [conclude("frontend", 0.9)]})
    await _run(provider, board=board)
    assert "geo connection pool exhausted" in provider.prompt_text(0)


async def test_service_claimed_by_another_agent_is_skipped() -> None:
    board = InvestigationBlackboard(GalaConfig())
    board.claim(key("geo"), owner="search")
    provider = ScriptedDecisionProvider({"frontend": [conclude("frontend", 0.2, next_neighbors=("geo",))]})
    await _run(provider, board=board, config=GalaConfig(neighbor_batch_size=1))
    # geo is taken, so the batch slot goes to the next unclaimed neighbor.
    assert provider.calls == ["frontend", "rate"]


class _FailingProvider(ScriptedDecisionProvider):
    """Raises for the services in `broken`; fails only the first `failures` calls when set."""

    def __init__(self, *args, broken=("frontend",), failures=None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.broken = set(broken)
        self.failures = failures
        self.attempts: list[str] = []

    async def complete_structured(self, **kwargs):
        service = _service_from(kwargs["messages"])
        self.attempts.append(service)
        if service in self.broken and (self.failures is None or self.failures > 0):
            if self.failures is not None:
                self.failures -= 1
            raise RuntimeError("provider down")
        return await super().complete_structured(**kwargs)


async def test_llm_error_records_inconclusive_finding_after_retries() -> None:
    provider = _FailingProvider()
    _, memory = await _run(provider, config=GalaConfig(graph_depth=0, investigator_attempts=3))
    assert provider.attempts == ["frontend"] * 3
    [finding] = memory.findings
    _assert_inconclusive(finding, "frontend")
    assert "agent_llm_error" in memory.quality_flags


async def test_llm_error_inconclusive_expands_in_topology_order() -> None:
    provider = _FailingProvider(default_confidence=0.3)
    _, memory = await _run(provider, config=GalaConfig(graph_depth=1, neighbor_batch_size=2))
    assert provider.attempts == ["frontend", "frontend", "geo", "rate"]
    assert [f.service.service_name for f in memory.findings] == ["frontend", "geo", "rate"]


async def test_transient_llm_failure_is_retried() -> None:
    provider = _FailingProvider({"frontend": [conclude("frontend", 0.9)]}, failures=1)
    _, memory = await _run(provider)
    assert provider.attempts == ["frontend", "frontend"]
    [finding] = memory.findings
    assert finding.confidence == 0.9
    assert "agent_llm_error" not in memory.quality_flags


async def test_token_budget_mid_service_records_inconclusive_and_stops() -> None:
    provider = ScriptedDecisionProvider(
        {"frontend": [tool_call("query_loki_logs", service="frontend")]}, tokens=60
    )
    final, memory = await _run(provider, config=GalaConfig(max_total_tokens=100))
    assert provider.calls == ["frontend"]
    [finding] = memory.findings
    _assert_inconclusive(finding, "frontend")
    assert final["stop_reason"] == "token_budget_exceeded"
    assert "token_budget_exceeded" in memory.quality_flags


async def test_token_budget_stops_agent() -> None:
    provider = ScriptedDecisionProvider(default_confidence=0.1, tokens=60)
    final, memory = await _run(provider, config=GalaConfig(max_total_tokens=100))
    assert provider.calls == ["frontend"]
    assert final["stop_reason"] == "token_budget_exceeded"


async def test_agent_records_trace_events() -> None:
    recorder = TraceRecorder()
    provider = ScriptedDecisionProvider(
        {"frontend": [tool_call("query_loki_logs", service="frontend"), conclude("frontend", 0.9)]}
    )
    await _run(provider, recorder=recorder)
    kinds = [event.kind.value for event in recorder.events if event.phase == "gala_agent"]
    assert kinds == ["rationale", "tool_action", "rationale", "observation"]


async def test_long_tool_summary_is_clipped_in_observation() -> None:
    from k8s_incident_agent.agent.tools.base import ToolResult

    class VerboseLogsTool(EchoLogsTool):
        async def execute(self, **kwargs):
            return ToolResult(status="success", summary="x" * 5_000)

    provider = ScriptedDecisionProvider(
        {"frontend": [tool_call("query_loki_logs", service="frontend"), conclude("frontend", 0.9)]}
    )
    await _run(provider, tools=[VerboseLogsTool()])
    prompt = provider.prompt_text(1)
    assert "x" * 512 in prompt
    assert "x" * 513 not in prompt
