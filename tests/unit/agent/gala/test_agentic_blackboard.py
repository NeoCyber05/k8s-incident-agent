"""Shared investigation memory M."""

from __future__ import annotations

from k8s_incident_agent.agent.gala.agentic.blackboard import InvestigationBlackboard
from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import InvestigationFinding
from tests.unit.agent.gala.agentic_helpers import evidence, key


def _finding(name: str, confidence: float = 0.4) -> InvestigationFinding:
    return InvestigationFinding(
        service=key(name),
        confidence=confidence,
        evidence_summary=f"summary {name}",
        causal_hypothesis=f"hypothesis {name}",
        supporting_evidence_ids=(f"ev-log-{name}",),
    )


def test_service_is_claimed_once() -> None:
    board = InvestigationBlackboard(GalaConfig())
    assert board.claim(key("geo"), owner="frontend") is True
    assert board.claim(key("geo"), owner="search") is False
    assert board.is_claimed(key("geo"))


def test_claim_respects_node_budget() -> None:
    board = InvestigationBlackboard(GalaConfig(max_investigated_nodes=1))
    assert board.claim(key("a"), owner="a") is True
    assert board.claim(key("b"), owner="b") is False
    assert "max_investigated_nodes_reached" in board.to_memory().quality_flags


def test_token_budget() -> None:
    board = InvestigationBlackboard(GalaConfig(max_total_tokens=100))
    board.add_usage(40, 40)
    assert not board.budget_exhausted
    board.add_usage(10, 10)
    assert board.budget_exhausted
    memory = board.to_memory()
    assert (memory.input_tokens, memory.output_tokens) == (50, 50)
    assert "token_budget_exceeded" in memory.quality_flags


def test_findings_get_conclusion_order_rank() -> None:
    board = InvestigationBlackboard(GalaConfig())
    board.record(_finding("geo"))
    board.record(_finding("rate"))
    ranks = {f.service.service_name: f.rank for f in board.to_memory().findings}
    assert ranks == {"geo": 1, "rate": 2}


def test_evidence_and_runbooks_are_tracked() -> None:
    board = InvestigationBlackboard(GalaConfig())
    board.add_evidence([evidence("ev-log-geo"), evidence("ev-runbook-1", type_="RUNBOOK")])
    board.add_evidence([evidence("ev-log-geo")])  # duplicate id ignored
    board.add_evidence_ids(["ev-metric-geo"])
    assert [item.id for item in board.evidence_items] == ["ev-log-geo", "ev-runbook-1"]
    assert board.runbook_evidence_ids == {"ev-runbook-1"}
    # Runbook IDs stay available as evidence items but are never offered as citable memory evidence.
    assert set(board.to_memory().evidence_ids) == {"ev-log-geo", "ev-metric-geo"}


def test_summary_shows_findings_and_in_progress_services() -> None:
    board = InvestigationBlackboard(GalaConfig())
    board.claim(key("geo"), owner="frontend")
    board.claim(key("rate"), owner="search")
    board.record(_finding("geo", confidence=0.55))
    summary = board.summary()
    assert summary["findings"][0]["service"] == "geo"
    assert summary["findings"][0]["confidence"] == 0.55
    assert summary["findings"][0]["causal_hypothesis"] == "hypothesis geo"
    assert summary["in_progress"] == [{"service": "rate", "agent": "search"}]


def test_memory_lists_evaluated_services() -> None:
    board = InvestigationBlackboard(GalaConfig())
    board.claim(key("geo"), owner="frontend")
    assert board.to_memory().evaluated_services == (key("geo"),)


def test_budget_flag_is_reported_without_polling_budget_exhausted() -> None:
    board = InvestigationBlackboard(GalaConfig(max_total_tokens=100))
    board.add_usage(60, 60)
    assert "token_budget_exceeded" in board.to_memory().quality_flags


def test_close_open_claims_records_inconclusive_findings_for_owner_only() -> None:
    board = InvestigationBlackboard(GalaConfig())
    board.claim(key("geo"), owner="frontend")
    board.claim(key("rate"), owner="frontend")
    board.claim(key("profile"), owner="search")
    board.record(_finding("geo", confidence=0.55))
    board.close_open_claims("frontend", "branch timed out")
    findings = {f.service.service_name: f for f in board.to_memory().findings}
    assert set(findings) == {"geo", "rate"}
    assert findings["geo"].confidence == 0.55
    rate = findings["rate"]
    assert rate.confidence == 0.0
    assert rate.causal_hypothesis.startswith("Inconclusive")
    assert rate.missing_information == ("branch timed out",)
    assert board.summary()["in_progress"] == [{"service": "profile", "agent": "search"}]
