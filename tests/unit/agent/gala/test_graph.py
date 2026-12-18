"""Unit tests for bounded graph-guided investigation and structured synthesis."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.agent.gala.bundles import build_diagnostic_bundle
from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.graph import (
    synthesize_result,
)
from k8s_incident_agent.agent.gala.models import (
    DependencyGraph,
    EdgeObservation,
    FusionCandidate,
    IncidentSnapshot,
    InvestigationFinding,
    InvestigationMemory,
    ServiceKey,
)
from k8s_incident_agent.rca.providers import (
    FakeStructuredProvider,
    StructuredLlmProvider,
)
from k8s_incident_agent.rca.schemas import RcaAnalysisResult


def _key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def _cand(name: str, rank: int, score: float = 0.5, confidence: float = 0.5) -> FusionCandidate:
    return FusionCandidate(
        service=_key(name),
        rank=rank,
        score=score,
        modality_agreement=1.0,
        mean_percentile=1.0,
        evidence_ids=(f"ev-metric-{name}",),
        confidence=confidence,
    )


def _edge(caller: str, callee: str) -> EdgeObservation:
    return EdgeObservation(
        caller=_key(caller),
        callee=_key(callee),
        source="tempo",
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


def _memory() -> InvestigationMemory:
    return InvestigationMemory(
        findings=(
            InvestigationFinding(
                service=_key("geo"),
                confidence=0.8,
                evidence_summary="Geo database exhausted connections",
                causal_hypothesis="Connection pool exhausted on database",
                supporting_evidence_ids=("ev-geo-db-conn-1",),
                counter_evidence_ids=(),
                missing_information=(),
                next_neighbor_ids=(),
                rank=1,
            ),
        ),
        evaluated_services=(_key("geo"),),
        evidence_ids=("ev-geo-db-conn-1",),
        quality_flags=(),
        input_tokens=100,
        output_tokens=50,
    )


class AlwaysInvalidCitationProvider(FakeStructuredProvider):
    def __init__(self):
        super().__init__(confidence=0.8, invalid_citations=True)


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
    assert len(result.root_causes[0].evidence_ids) >= 1
    assert all(not eid.startswith("ev-gala-localization-") for eid in result.root_causes[0].evidence_ids)
    assert len(result.summary) <= 500


def test_citation_gate_rejects_fake_id() -> None:
    from k8s_incident_agent.agent.gala.graph import validate_strict_citations, DirectSynthesisOutput, DirectRootCause

    cands = (_cand("geo", 1),)
    allowed = {"ev-valid-metric-1"}

    # 1. Fake evidence ID
    out_fake = DirectSynthesisOutput(
        summary="Test",
        root_causes=[
            DirectRootCause(
                rank=1,
                service="geo",
                title="Fault in geo",
                explanation="Geo has high latency",
                confidence=0.8,
                evidence_ids=["ev-fake-id-not-in-bundle"],
            )
        ],
    )
    valid, err = validate_strict_citations(out_fake, allowed, cands)
    assert not valid
    assert "not in allowed evidence" in str(err)

    # 2. Runbook evidence cited in root cause
    out_runbook = DirectSynthesisOutput(
        summary="Test",
        root_causes=[
            DirectRootCause(
                rank=1,
                service="geo",
                title="Fault in geo",
                explanation="Geo has high latency",
                confidence=0.8,
                evidence_ids=["ev-runbook-restart-pod"],
            )
        ],
    )
    valid, err = validate_strict_citations(out_runbook, allowed | {"ev-runbook-restart-pod"}, cands, runbook_evidence_ids={"ev-runbook-restart-pod"})
    assert not valid
    assert "runbook evidence" in str(err)

    # 3. Root cause service not in Top-3 candidates
    out_wrong_service = DirectSynthesisOutput(
        summary="Test",
        root_causes=[
            DirectRootCause(
                rank=1,
                service="unknown-service",
                title="Fault in unknown",
                explanation="Unknown failure",
                confidence=0.8,
                evidence_ids=["ev-valid-metric-1"],
            )
        ],
    )
    valid, err = validate_strict_citations(out_wrong_service, allowed, cands)
    assert not valid
    assert "not in Top-3" in str(err)


def test_fallback_deterministic() -> None:
    from k8s_incident_agent.agent.gala.graph import create_deterministic_fallback

    bundle = build_diagnostic_bundle(_snapshot(), _key("geo"))
    cand = FusionCandidate(
        service=_key("geo"),
        rank=1,
        score=0.67,
        modality_agreement=1.0,
        mean_percentile=1.0,
        confidence=0.67,  # Algorithmic confidence
        evidence_ids=("ev-geo-metric-cpu",),
    )
    fallback = create_deterministic_fallback(bundle, [cand], allowed_evidence={"ev-geo-metric-cpu"})
    assert fallback.overall_confidence == 0.67
    assert fallback.root_causes[0].confidence == 0.67
    assert fallback.root_causes[0].evidence_ids == ["ev-geo-metric-cpu"]
    assert all(not eid.startswith("ev-gala-localization-") for eid in fallback.root_causes[0].evidence_ids)
    assert all(not eid.startswith("ev-runbook") for eid in fallback.root_causes[0].evidence_ids)


class _FixedSynthesisProvider:
    def __init__(self, output) -> None:
        self.output = output

    async def complete_structured(self, *, messages, response_model, temperature, timeout_seconds):
        from k8s_incident_agent.rca.providers import StructuredCompletion

        return StructuredCompletion(value=self.output, input_tokens=1, output_tokens=1)


@pytest.mark.asyncio
async def test_agent_found_neighbor_root_cause_outside_top_k_is_accepted() -> None:
    from k8s_incident_agent.agent.gala.models import SynthesisOutput

    # geo was reached by an agent from candidate frontend; it is not itself a top-k candidate.
    bundle = build_diagnostic_bundle(_snapshot(), _key("frontend"))
    output = SynthesisOutput(
        summary="geo connection pool exhausted",
        root_cause_services=["geo"],
        confidence=0.8,
        supporting_evidence_ids=["ev-geo-db-conn-1"],
    )
    result = await synthesize_result(
        _memory(),
        bundle,
        _FixedSynthesisProvider(output),
        GalaConfig(),
        top_candidates=(_cand("frontend", 1),),
    )
    assert not any("Deterministic fallback" in step for step in result.reasoning_steps)
    assert result.root_causes[0].title == "Root cause in service geo"


def test_citation_gate_accepts_extra_root_services() -> None:
    from k8s_incident_agent.agent.gala.graph import validate_strict_citations, DirectSynthesisOutput, DirectRootCause

    out = DirectSynthesisOutput(
        summary="Test",
        root_causes=[
            DirectRootCause(
                rank=1,
                service="geo",
                title="Fault in geo",
                explanation="Geo pool exhausted",
                confidence=0.8,
                evidence_ids=["ev-valid-metric-1"],
            )
        ],
    )
    cands = (_cand("frontend", 1),)
    assert validate_strict_citations(out, {"ev-valid-metric-1"}, cands)[0] is False
    assert validate_strict_citations(out, {"ev-valid-metric-1"}, cands, extra_root_services={"geo"})[0] is True
