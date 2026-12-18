"""InvestigatorDecision contract."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from k8s_incident_agent.agent.gala.agentic.schemas import InvestigatorDecision
from tests.unit.agent.gala.agentic_helpers import conclude, tool_call


def test_tool_call_decision_parses() -> None:
    decision = InvestigatorDecision.model_validate(tool_call("query_loki_logs", service="geo"))
    assert decision.kind == "call_tool"
    assert decision.tool_call is not None
    assert decision.tool_call.args == {"service": "geo"}


def test_conclude_decision_parses_from_json() -> None:
    raw = json.dumps(conclude("geo", 0.7, supporting=("ev-1",), next_neighbors=("mongo",)))
    decision = InvestigatorDecision.model_validate_json(raw)
    assert decision.conclusion is not None
    assert list(decision.conclusion.next_neighbor_ids) == ["mongo"]


def test_call_tool_requires_tool_call() -> None:
    with pytest.raises(ValidationError):
        InvestigatorDecision(kind="call_tool")


def test_conclude_requires_conclusion_and_no_tool_call() -> None:
    with pytest.raises(ValidationError):
        InvestigatorDecision(kind="conclude")
    payload = conclude("geo", 0.5)
    payload["tool_call"] = {"name": "query_loki_logs", "args": {}}
    with pytest.raises(ValidationError):
        InvestigatorDecision.model_validate(payload)


def test_long_rationale_is_clipped_not_rejected() -> None:
    payload = tool_call("query_loki_logs", service="geo")
    payload["rationale"] = "x" * 2_000
    assert len(InvestigatorDecision.model_validate(payload).rationale) == 500
