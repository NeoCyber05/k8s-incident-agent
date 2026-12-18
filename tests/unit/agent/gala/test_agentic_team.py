"""Investigation team: concurrent agents sharing blackboard M."""

from __future__ import annotations

import asyncio

from k8s_incident_agent.agent.gala.agentic import run_agentic_investigation
from k8s_incident_agent.agent.gala.agentic.tool_gateway import ScopedToolGateway
from k8s_incident_agent.agent.gala.config import GalaConfig
from tests.unit.agent.gala.agentic_helpers import (
    EchoLogsTool,
    ScriptedDecisionProvider,
    _service_from,
    bundle_builder,
    cand,
    conclude,
    registry,
    shared_geo_graph,
    tool_call,
)


async def _run(provider, candidates, config=None):
    graph = shared_geo_graph()
    build = bundle_builder(graph)
    gateway = ScopedToolGateway(registry(EchoLogsTool()), environment="benchmark", graph=graph, bundle_builder=build)
    return await run_agentic_investigation(
        top_candidates=candidates,
        graph=graph,
        bundle_builder=build,
        provider=provider,
        gateway=gateway,
        config=config or GalaConfig(),
    )


async def test_one_agent_per_candidate_and_shared_service_evaluated_once() -> None:
    provider = ScriptedDecisionProvider(default_confidence=0.2, delay_seconds=0.001)
    result = await _run(provider, (cand("frontend", 1), cand("search", 2), cand("profile", 3)))
    assert sorted(set(provider.calls)) == ["frontend", "geo", "profile", "search"]
    assert provider.calls.count("geo") == 1
    assert sorted(r["candidate"] for r in result.branch_reports) == ["frontend", "profile", "search"]


class InFlightProvider(ScriptedDecisionProvider):
    """Tracks the peak number of concurrent LLM calls."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.in_flight = 0
        self.peak = 0

    async def complete_structured(self, **kwargs):
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            await asyncio.sleep(0.02)
            return await super().complete_structured(**kwargs)
        finally:
            self.in_flight -= 1


async def test_concurrency_limits_parallel_agents_but_runs_every_candidate() -> None:
    provider = InFlightProvider(default_confidence=0.9)
    result = await _run(
        provider,
        (cand("frontend", 1), cand("search", 2), cand("profile", 3)),
        GalaConfig(agent_concurrency=2),
    )
    assert sorted(r["candidate"] for r in result.branch_reports) == ["frontend", "profile", "search"]
    assert 1 <= provider.peak <= 2


async def test_tool_evidence_reaches_result_and_memory() -> None:
    provider = ScriptedDecisionProvider(
        {
            "frontend": [
                tool_call("query_loki_logs", service="frontend"),
                conclude("frontend", 0.9, supporting=("ev-log-frontend",)),
            ]
        }
    )
    result = await _run(provider, (cand("frontend", 1),))
    assert [item.id for item in result.evidence_items] == ["ev-log-frontend"]
    assert "ev-log-frontend" in result.memory.evidence_ids
    assert "ev-metric-frontend" in result.memory.evidence_ids  # candidate evidence kept


async def test_branch_timeout_is_flagged() -> None:
    provider = ScriptedDecisionProvider(delay_seconds=1)
    result = await _run(provider, (cand("frontend", 1),), GalaConfig(per_branch_timeout_seconds=0.05))
    assert "investigation_timeout" in result.memory.quality_flags
    assert result.branch_reports[0]["stop_reason"] == "timeout"
    # The claimed-but-unconcluded candidate still leaves an (inconclusive) finding in M.
    [finding] = result.memory.findings
    assert finding.service.service_name == "frontend"
    assert finding.confidence == 0.0


async def test_whole_run_timeout_keeps_reports_of_finished_branches() -> None:
    class SlowForProfile(ScriptedDecisionProvider):
        async def complete_structured(self, **kwargs):
            service = _service_from(kwargs["messages"])
            # frontend finishes after 30 ms; profile then starts, so its per-branch deadline
            # falls after the whole-run deadline and the whole-run timeout fires first.
            await asyncio.sleep(1 if service == "profile" else 0.03)
            return await super().complete_structured(**kwargs)

    result = await _run(
        SlowForProfile(default_confidence=0.9),
        (cand("frontend", 1), cand("profile", 2)),
        GalaConfig(agent_concurrency=1, per_branch_timeout_seconds=0.1, whole_run_timeout_seconds=0.1),
    )
    assert "investigation_timeout" in result.memory.quality_flags
    assert [r["candidate"] for r in result.branch_reports] == ["frontend"]
    # profile was claimed but cut off by the whole-run timeout: it still leaves an inconclusive finding.
    findings = {f.service.service_name: f.confidence for f in result.memory.findings}
    assert findings == {"frontend": 0.9, "profile": 0.0}


async def test_no_candidates_returns_empty_memory() -> None:
    result = await _run(ScriptedDecisionProvider(), ())
    assert result.memory.findings == ()
    assert result.branch_reports == ()
