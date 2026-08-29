import json
from pathlib import Path
import pytest
from pydantic import ValidationError

from aiops_its.rca.schemas import RcaAnalysisResult, RootCause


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
