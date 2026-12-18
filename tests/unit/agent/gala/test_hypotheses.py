from k8s_incident_agent.agent.gala.hypotheses import build_investigation_hypotheses
from k8s_incident_agent.agent.gala.models import InvestigationFinding, InvestigationMemory
from k8s_incident_agent.rca.schemas import RcaAnalysisResult

from tests.unit.agent.gala.agentic_helpers import cand, key


def _finding(name: str, rank: int, confidence: float, **extra) -> InvestigationFinding:
    return InvestigationFinding(
        service=key(name),
        confidence=confidence,
        evidence_summary=f"summary {name}",
        causal_hypothesis=f"hypothesis {name}",
        supporting_evidence_ids=extra.pop("supporting", (f"ev-metric-{name}",)),
        rank=rank,
        **extra,
    )


def _result(root_service: str) -> RcaAnalysisResult:
    return RcaAnalysisResult.model_validate(
        {
            "summary": "s",
            "root_causes": [
                {
                    "rank": 1,
                    "title": f"Root cause in service {root_service}",
                    "explanation": "e",
                    "confidence": 0.9,
                    "evidence_ids": [f"ev-metric-{root_service}"],
                    "service": root_service,
                }
            ],
            "overall_confidence": 0.9,
        }
    )


def test_agentic_tree_follows_neighbor_walk_and_classifies_findings():
    memory = InvestigationMemory(
        findings=(
            _finding("frontend", 1, 0.5, next_neighbor_ids=("geo", "rate")),
            _finding("geo", 2, 0.9),
            _finding(
                "rate",
                3,
                0.1,
                supporting=(),
                counter_evidence_ids=("ev-metric-rate",),
            ),
        )
    )

    hypotheses = build_investigation_hypotheses(
        top_candidates=[cand("frontend", 1), cand("search", 2)],
        analysis_result=_result("geo"),
        memory=memory,
    )

    by_id = {h.id: h for h in hypotheses}
    assert [h.id for h in hypotheses] == ["hyp-frontend", "hyp-search", "hyp-geo", "hyp-rate"]
    assert by_id["hyp-frontend"].parent_id is None
    assert by_id["hyp-frontend"].status == "INCONCLUSIVE"
    assert by_id["hyp-search"].status == "INCONCLUSIVE"
    assert "chưa được điều tra" in by_id["hyp-search"].rationale
    assert by_id["hyp-geo"].parent_id == "hyp-frontend"
    assert by_id["hyp-geo"].status == "VALIDATED"
    assert by_id["hyp-geo"].root_cause_rank == 1
    assert by_id["hyp-rate"].parent_id == "hyp-frontend"
    assert by_id["hyp-rate"].status == "INVALIDATED"
    assert by_id["hyp-rate"].counter_evidence_ids == ["ev-metric-rate"]


def test_direct_synthesis_marks_selected_candidate_validated():
    hypotheses = build_investigation_hypotheses(
        top_candidates=[cand("geo", 1), cand("rate", 2)],
        analysis_result=_result("geo"),
    )

    assert [(h.id, h.status) for h in hypotheses] == [
        ("hyp-geo", "VALIDATED"),
        ("hyp-rate", "INCONCLUSIVE"),
    ]
