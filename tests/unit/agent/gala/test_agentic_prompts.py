"""Investigator decision prompt."""

from __future__ import annotations

from k8s_incident_agent.agent.gala.agentic.prompts import build_decision_prompt
from tests.unit.agent.gala.agentic_helpers import bundle_builder, chain_graph, key


def _messages(step: int = 1, max_steps: int = 4, observations=None, memory=None):
    graph = chain_graph()
    return build_decision_prompt(
        focus=key("frontend"),
        bundle=bundle_builder(graph)(key("frontend")),
        neighbors=[
            {"service": "geo", "direction": "callee"},
            {"service": "gateway", "direction": "caller"},
        ],
        observations=observations or [],
        memory_summary=memory or {"findings": [], "in_progress": []},
        tools=[{"name": "query_loki_logs", "description": "logs", "parameters": {}}],
        citable_evidence_ids=["ev-log-frontend"],
        step=step,
        max_steps=max_steps,
    )


def test_prompt_names_focus_service_on_its_own_line() -> None:
    user = _messages()[1]["content"]
    assert "Service under investigation: frontend" in user.splitlines()


def test_prompt_contains_neighbors_tools_and_citable_ids() -> None:
    user = _messages()[1]["content"]
    assert '"direction": "caller"' in user
    assert '"query_loki_logs"' in user
    assert '"ev-log-frontend"' in user


def test_prompt_carries_observations_and_shared_memory() -> None:
    user = _messages(
        observations=[{"tool": "query_loki_logs", "summary": "3 error logs", "evidence_ids": ["ev-log-frontend"]}],
        memory={"findings": [{"service": "geo", "causal_hypothesis": "pool exhausted"}], "in_progress": []},
    )[1]["content"]
    assert "3 error logs" in user
    assert "pool exhausted" in user


def test_final_step_forces_conclusion() -> None:
    assert "MUST return kind=\"conclude\"" in _messages(step=4, max_steps=4)[1]["content"]
    assert "MUST return" not in _messages(step=1, max_steps=4)[1]["content"]


def test_system_prompt_describes_both_actions() -> None:
    system = _messages()[0]["content"]
    assert '"kind": "call_tool"' in system
    assert '"kind": "conclude"' in system


def test_payload_json_is_compact() -> None:
    user = _messages()[1]["content"]
    assert '\n  "step"' not in user  # no indent=2 pretty-printing
    assert len(user.splitlines()) <= 3
