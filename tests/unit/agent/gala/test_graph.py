"""Unit tests for bounded graph-guided investigation and structured synthesis."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from aiops_its.agent.gala.bundles import build_diagnostic_bundle
from aiops_its.agent.gala.config import GalaConfig
from aiops_its.agent.gala.graph import (
    run_graph_guided_investigation,
    synthesize_result,
)
from aiops_its.agent.gala.models import (
    DependencyGraph,
    DiagnosticBundle,
    EdgeObservation,
    FusionCandidate,
    IncidentSnapshot,
    InvestigationFinding,
    InvestigationMemory,
    ServiceKey,
)
from aiops_its.rca.providers import (
    FakeStructuredProvider,
    StructuredCompletion,
    StructuredLlmProvider,
)
from aiops_its.rca.schemas import RcaAnalysisResult


def _key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def _cand(name: str, rank: int, score: float = 0.5) -> FusionCandidate:
    return FusionCandidate(
        service=_key(name),
        rank=rank,
        score=score,
        modality_agreement=1.0,
        mean_percentile=1.0,
        evidence_ids=(f"ev-gala-localization-{name}",),
        confidence=0.5,
    )


def _edge(caller: str, callee: str) -> EdgeObservation:
    return EdgeObservation(
        caller=_key(caller),
        callee=_key(callee),
        source="jaeger",
        observed_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        call_count=10,
        error_count=0,
        latency_ms=(10.0,),
        evidence_ids=(f"ev-edge-{caller}-{callee}",),
        propagates_failure=False,
        causal_claim_allowed=True,
    )


def _snapshot() -> IncidentSnapshot:
    return IncidentSnapshot(
        snapshot_id="snap-graph-test",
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


def _graph() -> DependencyGraph:
    # frontend -> geo, search -> geo, profile -> geo
    e1 = _edge("frontend", "geo")
    e2 = _edge("search", "geo")
    e3 = _edge("profile", "geo")
    return DependencyGraph(
        nodes=(_key("frontend"), _key("search"), _key("profile"), _key("geo")),
        edges=(e1, e2, e3),
        traversable_edges=(e1, e2, e3),
        context_edges=(),
    )


def _top3_sharing_geo() -> tuple[FusionCandidate, ...]:
    return (
        _cand("frontend", 1),
        _cand("search", 2),
        _cand("profile", 3),
    )


def _bundles():
    snap = _snapshot()
    g = _graph()
    def get_bundle(service: ServiceKey) -> DiagnosticBundle:
        return build_diagnostic_bundle(snap, service, graph=g)
    return get_bundle


def _memory() -> InvestigationMemory:
    return InvestigationMemory(
        findings=(
            InvestigationFinding(
                service=_key("geo"),
                confidence=0.8,
                evidence_summary="Geo database exhausted connections",
                causal_hypothesis="Connection pool exhausted on database",
                supporting_evidence_ids=("ev-gala-localization-geo",),
                counter_evidence_ids=(),
                missing_information=(),
                next_neighbor_ids=(),
                rank=1,
            ),
        ),
        evaluated_services=(_key("geo"),),
        evidence_ids=("ev-gala-localization-geo",),
        quality_flags=(),
        input_tokens=100,
        output_tokens=50,
    )


class AlwaysInvalidCitationProvider(FakeStructuredProvider):
    def __init__(self):
        super().__init__(confidence=0.8, invalid_citations=True)


@pytest.mark.asyncio
async def test_branches_share_global_evaluation_memory() -> None:
    # 3 branches investigating frontend, search, profile all point to "geo"
    # When branches investigate neighbors, "geo" should only be evaluated ONCE.
    provider = FakeStructuredProvider(confidence=0.2)  # < 0.6 so it explores neighbors
    memory = await run_graph_guided_investigation(
        _top3_sharing_geo(),
        _graph(),
        _bundles(),
        provider,
        GalaConfig(agent_concurrency=3, max_investigated_nodes=12),
    )
    assert provider.services.count("geo") == 1
    assert len(memory.findings) <= 12


@pytest.mark.asyncio
async def test_unknown_citation_retries_then_uses_deterministic_fallback() -> None:
    bundle = build_diagnostic_bundle(_snapshot(), _key("geo"))
    result = await synthesize_result(
        _memory(),
        bundle,
        AlwaysInvalidCitationProvider(),
        GalaConfig(synthesis_attempts=2),
    )
    assert len(result.root_causes) >= 1
    assert result.root_causes[0].evidence_ids == ["ev-gala-localization-geo"]
    assert len(result.summary) <= 500


@pytest.mark.asyncio
async def test_high_confidence_stops_branch_investigation() -> None:
    # Provider returns confidence 0.85 (>= 0.6 pruning threshold)
    provider = FakeStructuredProvider(confidence=0.85)
    memory = await run_graph_guided_investigation(
        (_cand("frontend", 1),),
        _graph(),
        _bundles(),
        provider,
        GalaConfig(),
    )
    # Since confidence >= 0.6, it shouldn't explore "geo"
    assert "geo" not in provider.services
    assert len(memory.findings) == 1
