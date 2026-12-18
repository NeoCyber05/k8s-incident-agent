"""The shared fake provider must drive agent-mode pipelines in integration tests."""

from __future__ import annotations

from k8s_incident_agent.agent.gala.agentic.schemas import InvestigatorDecision
from k8s_incident_agent.rca.providers import FakeStructuredProvider


async def test_fake_provider_concludes_on_focus_service() -> None:
    provider = FakeStructuredProvider(confidence=0.7)
    completion = await provider.complete_structured(
        messages=[{"role": "user", "content": 'Service under investigation: geo\n{"citable": ["ev-log-geo"]}'}],
        response_model=InvestigatorDecision,
        temperature=0.0,
        timeout_seconds=5,
    )
    decision = completion.value
    assert decision.kind == "conclude"
    assert decision.conclusion.service == "geo"
    assert decision.conclusion.confidence == 0.7
    assert list(decision.conclusion.supporting_evidence_ids) == ["ev-log-geo"]
    assert provider.services == ["geo"]
