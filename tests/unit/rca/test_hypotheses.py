from k8s_incident_agent.rca.hypotheses import finalize_hypotheses, hypotheses_from_analysis
from k8s_incident_agent.rca.schemas import Hypothesis, RcaAnalysisResult


def _result(**overrides) -> RcaAnalysisResult:
    payload = {
        "summary": "Độ trễ tăng do CPU database",
        "root_causes": [
            {
                "rank": 1,
                "title": "CPU database cạn kiệt",
                "explanation": "CPU flight-db đạt 98%",
                "confidence": 0.82,
                "evidence_ids": ["ev-metric-1"],
            },
            {
                "rank": 2,
                "title": "Query engine chậm",
                "explanation": "Span execute_search chậm",
                "confidence": 0.4,
                "evidence_ids": ["ev-trace-1"],
            },
        ],
        "rejected_hypotheses": [
            {
                "title": "Khoá database",
                "reason": "Không có span lock wait",
                "counter_evidence_ids": ["ev-trace-1", "ev-unknown"],
            }
        ],
        "overall_confidence": 0.8,
    }
    payload.update(overrides)
    return RcaAnalysisResult.model_validate(payload)


def test_root_causes_and_rejected_hypotheses_map_to_statuses():
    hypotheses = hypotheses_from_analysis(_result())

    assert [(h.id, h.status, h.root_cause_rank) for h in hypotheses] == [
        ("hyp-rc-1", "VALIDATED", 1),
        ("hyp-rc-2", "INCONCLUSIVE", 2),
        ("hyp-rejected-1", "INVALIDATED", None),
    ]
    assert hypotheses[2].rationale == "Không có span lock wait"


def test_finalize_remaps_ids_and_drops_uncollected_citations():
    hypotheses = finalize_hypotheses(
        _result(),
        evidence_id_mapping={"ev-trace-1": "ev-trace-1-persisted"},
        allowed_evidence_ids={"ev-metric-1", "ev-trace-1"},
    )

    rejected = hypotheses[2]
    assert rejected["counter_evidence_ids"] == ["ev-trace-1-persisted"]
    assert hypotheses[1]["supporting_evidence_ids"] == ["ev-trace-1-persisted"]


def test_explicit_tree_wins_and_dangling_parents_are_detached():
    explicit = [
        Hypothesis(id="hyp-a", title="A", status="VALIDATED", confidence=0.9),
        Hypothesis(id="hyp-b", parent_id="hyp-a", title="B", status="INVALIDATED"),
        Hypothesis(id="hyp-c", parent_id="hyp-missing", title="C", status="INCONCLUSIVE"),
        Hypothesis(id="hyp-d", parent_id="hyp-d", title="D", status="INCONCLUSIVE"),
    ]

    hypotheses = finalize_hypotheses(_result(hypotheses=explicit))

    assert [(h["id"], h["parent_id"]) for h in hypotheses] == [
        ("hyp-a", None),
        ("hyp-b", "hyp-a"),
        ("hyp-c", None),
        ("hyp-d", None),
    ]


def test_analysis_result_without_rejected_hypotheses_stays_valid():
    result = _result(rejected_hypotheses=[])

    assert [h.status for h in hypotheses_from_analysis(result)] == ["VALIDATED", "INCONCLUSIVE"]
