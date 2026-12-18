import json
from pathlib import Path
import pytest
from pydantic import ValidationError

from k8s_incident_agent.rca.schemas import RcaAnalysisResult, RcaReportSchema, RootCause


@pytest.fixture
def valid_llm_json():
    path = Path(__file__).parent.parent.parent / "fixtures" / "llm" / "valid_rca.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def test_valid_rca_schema_parses(valid_llm_json):
    result = RcaAnalysisResult.model_validate(valid_llm_json)
    assert result.summary is not None
    assert len(result.root_causes) == 1
    assert result.root_causes[0].rank == 1
    assert result.root_causes[0].confidence == 0.92
    assert "ev-metric-http_requests_5xx_rate" in result.root_causes[0].evidence_ids


def test_rca_schema_rejects_duplicate_ranks(valid_llm_json):
    invalid_data = dict(valid_llm_json)
    invalid_data["root_causes"] = [
        {
            "rank": 1,
            "title": "Cause 1",
            "explanation": "Exp 1",
            "confidence": 0.8,
            "evidence_ids": ["ev-1"],
        },
        {
            "rank": 1,  # duplicate rank
            "title": "Cause 2",
            "explanation": "Exp 2",
            "confidence": 0.7,
            "evidence_ids": ["ev-2"],
        },
    ]

    with pytest.raises(ValidationError, match="unique sequential ranks"):
        RcaAnalysisResult.model_validate(invalid_data)


def test_rca_schema_rejects_empty_evidence_ids(valid_llm_json):
    invalid_data = dict(valid_llm_json)
    invalid_data["root_causes"] = [
        {
            "rank": 1,
            "title": "Cause 1",
            "explanation": "Exp 1",
            "confidence": 0.8,
            "evidence_ids": [],  # empty
        }
    ]

    with pytest.raises(ValidationError):
        RcaAnalysisResult.model_validate(invalid_data)


def _valid_report_payload():
    return {
        "id": "report-1",
        "run_id": "run-1",
        "summary": "Database latency increased",
        "root_causes": [{
            "rank": 1,
            "title": "Connection pool pressure",
            "explanation": "Pool wait time increased",
            "confidence": 0.8,
            "evidence_ids": ["ev-1"],
        }],
        "suggested_actions": [],
        "overall_confidence": 0.8,
        "created_at": "2026-09-06T10:00:00Z",
    }


def _trace_event(sequence):
    return {
        "id": f"trace-{sequence}",
        "sequence": sequence,
        "phase": "collect",
        "kind": "observation",
        "status": "completed",
        "evidence_ids": [],
    }


def test_rca_report_schema_accepts_absent_legacy_trace():
    report = RcaReportSchema.model_validate(_valid_report_payload())

    assert report.trace_events == []


@pytest.mark.parametrize("sequences", ([1, 1], [2, 1]))
def test_rca_report_schema_rejects_duplicate_or_unordered_trace_sequences(sequences):
    payload = _valid_report_payload()
    payload["trace_events"] = [_trace_event(sequence) for sequence in sequences]

    with pytest.raises(ValidationError, match="strictly increasing positive"):
        RcaReportSchema.model_validate(payload)


@pytest.mark.parametrize("sequence", (True, "1", 1.0, 0, -1))
def test_rca_report_schema_rejects_coerced_or_non_positive_trace_sequences(sequence):
    payload = _valid_report_payload()
    payload["trace_events"] = [_trace_event(sequence)]

    with pytest.raises(ValidationError):
        RcaReportSchema.model_validate(payload)
