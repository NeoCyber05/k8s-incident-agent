"""Integration pipeline tests for GALA+ graph-augmented RCA engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import pytest

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import ServiceKey
from k8s_incident_agent.agent.gala.runner import run_gala_graph
from k8s_incident_agent.agent.tools.base import ToolRegistry
from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem
from k8s_incident_agent.rca.providers import FakeStructuredProvider
from k8s_incident_agent.rca.trace import TraceRecorder


def load_fixture(fixture_name: str) -> tuple[AlertRecord, EvidenceBundle, dict[str, Any]]:
    path = Path("tests/fixtures/gala") / fixture_name
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    obs = data["observations"]
    alert_raw = obs["alert"]
    from datetime import datetime, timezone
    from k8s_incident_agent.alerts.domain import AlertStatus

    labels = dict(alert_raw.get("labels", {}))
    labels["target_id"] = alert_raw.get("target_id", "hotel-reservation")

    alert = AlertRecord(
        id=alert_raw["id"],
        fingerprint=alert_raw["fingerprint"],
        alert_name=alert_raw.get("rule_name", "TestAlert"),
        service=labels.get("service", "frontend"),
        environment=labels.get("env", "production"),
        severity=alert_raw.get("severity", "critical"),
        status=AlertStatus.FIRING,
        starts_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        labels=labels,
        annotations=alert_raw.get("annotations", {}),
    )

    items = [
        EvidenceItem(
            id=item["id"],
            type=item["type"],
            query_template_id=item["query_template_id"],
            parameters=item["parameters"],
            time_range=item["time_range"],
            checksum=item["checksum"],
            redacted_excerpt=item["redacted_excerpt"],
            parsed=item["parsed"],
        )
        for item in obs["evidence_items"]
    ]

    bundle = EvidenceBundle(
        alert_id=alert.id,
        window={"start": "2026-09-23T09:40:00Z", "end": "2026-09-23T10:05:00Z"},
        items=items,
    )
    return alert, bundle, data["expected"]


@pytest.mark.asyncio
async def test_replay_has_identical_top3_and_content_digests() -> None:
    """Ensure two independent runs on the same fixture yield identical top-3 and digests."""
    alert1, bundle1, expected = load_fixture("downstream_dependency_fault.json")
    alert2, bundle2, _ = load_fixture("downstream_dependency_fault.json")

    provider1 = FakeStructuredProvider()
    provider2 = FakeStructuredProvider()
    collector = EvidenceCollector(None, None, None)

    res1 = await run_gala_graph(alert=alert1, evidence_collector=collector, llm_provider=provider1, bundle=bundle1)
    res2 = await run_gala_graph(alert=alert2, evidence_collector=collector, llm_provider=provider2, bundle=bundle2)

    assert res1["status"] == "completed"
    assert res2["status"] == "completed"

    # Extract top-3 services from analysis results
    top3_1 = [rc.title for rc in res1["analysis_result"].root_causes]
    top3_2 = [rc.title for rc in res2["analysis_result"].root_causes]
    assert top3_1 == top3_2

    # Extract content digests of derived evidence items
    digests1 = [
        it.metadata.get("content_digest")
        for it in res1["bundle"].items
        if it.metadata and "content_digest" in it.metadata
    ]
    digests2 = [
        it.metadata.get("content_digest")
        for it in res2["bundle"].items
        if it.metadata and "content_digest" in it.metadata
    ]
    assert len(digests1) > 0
    assert digests1 == digests2

    # Verify that downstream root cause is identified
    assert any(expected["root_cause_service"] in rc.title for rc in res1["analysis_result"].root_causes)


@pytest.mark.asyncio
async def test_caller_local_fault_preserves_caller_root_cause() -> None:
    """Ensure caller-local failure is not incorrectly attributed to healthy callee."""
    alert, bundle, expected = load_fixture("caller_local_fault.json")
    provider = FakeStructuredProvider()
    collector = EvidenceCollector(None, None, None)

    res = await run_gala_graph(alert=alert, evidence_collector=collector, llm_provider=provider, bundle=bundle)
    assert res["status"] == "completed"

    root_causes = res["analysis_result"].root_causes
    assert len(root_causes) > 0

    # Primary root cause must be frontend (caller), never catalog (healthy callee)
    primary_title = root_causes[0].title
    assert expected["root_cause_service"] in primary_title
    assert expected["callee_healthy"] not in primary_title


@pytest.mark.asyncio
async def test_all_signals_missing_returns_insufficient_data_without_llm() -> None:
    """Ensure that with empty evidence, the pipeline halts without invoking the LLM."""
    from datetime import datetime, timezone
    from k8s_incident_agent.alerts.domain import AlertStatus

    alert = AlertRecord(
        id="alert-empty-01",
        fingerprint="fp-empty-01",
        alert_name="EmptyRule",
        service="unknown",
        environment="production",
        severity="INFO",
        status=AlertStatus.FIRING,
        starts_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        labels={"service": "unknown", "target_id": "hotel-reservation"},
        annotations={},
    )
    bundle = EvidenceBundle(alert_id=alert.id, window={}, items=[])

    class CountingLlmProvider(FakeStructuredProvider):
        def __init__(self) -> None:
            super().__init__()
            self.call_count = 0

        async def complete_structured(self, **kwargs: Any) -> Any:
            self.call_count += 1
            return await super().complete_structured(**kwargs)

    provider = CountingLlmProvider()
    collector = EvidenceCollector(None, None, None)

    res = await run_gala_graph(alert=alert, evidence_collector=collector, llm_provider=provider, bundle=bundle)
    assert res["status"] == "insufficient_data"
    assert provider.call_count == 0


@pytest.mark.asyncio
async def test_hard_budget_max_investigated_nodes_cap() -> None:
    """Ensure investigated nodes cannot exceed the configured cap (e.g. 12)."""
    alert, bundle, _ = load_fixture("downstream_dependency_fault.json")
    provider = FakeStructuredProvider()
    collector = EvidenceCollector(None, None, None)

    cfg = GalaConfig(max_investigated_nodes=2)
    res = await run_gala_graph(
        alert=alert,
        evidence_collector=collector,
        llm_provider=provider,
        bundle=bundle,
        config=cfg,
    )
    assert res["status"] == "completed"
    assert len(res["analysis_result"].root_causes) <= 2


@pytest.mark.asyncio
async def test_direct_synthesis_vs_graph_investigator_benchmark() -> None:
    """Benchmark comparative test between direct_synthesis (1-shot) and graph_investigator modes."""
    alert1, bundle1, expected = load_fixture("downstream_dependency_fault.json")
    alert2, bundle2, _ = load_fixture("downstream_dependency_fault.json")

    class TrackingLlmProvider(FakeStructuredProvider):
        def __init__(self) -> None:
            super().__init__()
            self.call_count = 0

        async def complete_structured(self, **kwargs: Any) -> Any:
            self.call_count += 1
            return await super().complete_structured(**kwargs)

    provider_direct = TrackingLlmProvider()
    provider_graph = TrackingLlmProvider()
    collector = EvidenceCollector(None, None, None)

    cfg_direct = GalaConfig(investigation_mode="direct_synthesis")
    cfg_graph = GalaConfig(investigation_mode="graph_investigator")

    res_direct = await run_gala_graph(
        alert=alert1,
        evidence_collector=collector,
        llm_provider=provider_direct,
        bundle=bundle1,
        config=cfg_direct,
    )
    res_graph = await run_gala_graph(
        alert=alert2,
        evidence_collector=collector,
        llm_provider=provider_graph,
        bundle=bundle2,
        config=cfg_graph,
    )

    assert res_direct["status"] == "completed"
    assert res_graph["status"] == "completed"

    # Both must identify the expected root cause
    assert any(expected["root_cause_service"] in rc.title for rc in res_direct["analysis_result"].root_causes)
    assert any(expected["root_cause_service"] in rc.title for rc in res_graph["analysis_result"].root_causes)

    # 1-Shot Direct Synthesis uses exactly 1 LLM call
    assert provider_direct.call_count == 1
    # Graph investigator explores nodes and synthesizes (>= 2 LLM calls)
    assert provider_graph.call_count >= 2
    assert provider_direct.call_count < provider_graph.call_count



async def test_graph_investigator_runs_agent_team() -> None:
    alert, bundle, expected = load_fixture("downstream_dependency_fault.json")
    provider = FakeStructuredProvider(confidence=0.9)

    result = await run_gala_graph(
        alert=alert,
        evidence_collector=EvidenceCollector(None, None, None),
        llm_provider=provider,
        bundle=bundle,
        config=GalaConfig(investigation_mode="graph_investigator"),
        trace_recorder=TraceRecorder(),
        tool_registry=ToolRegistry(),
    )

    assert result["status"] == "completed"
    assert any(event.phase == "gala_agent" for event in result["trace_events"])
    assert result["analysis_result"].root_causes


async def test_graph_investigator_counts_agent_failure_flags() -> None:
    from k8s_incident_agent.agent.gala.agentic.schemas import InvestigatorDecision
    from k8s_incident_agent.platform_kernel.metrics import AIOPS_REGISTRY

    class DecisionsDownProvider(FakeStructuredProvider):
        async def complete_structured(self, *, messages, response_model, temperature, timeout_seconds):
            if response_model is InvestigatorDecision:
                raise RuntimeError("decisions unavailable")
            return await super().complete_structured(
                messages=messages,
                response_model=response_model,
                temperature=temperature,
                timeout_seconds=timeout_seconds,
            )

    def count() -> float:
        return AIOPS_REGISTRY.get_sample_value("aiops_gala_stop_reason_total", {"reason": "agent_llm_error"}) or 0.0

    alert, bundle, _ = load_fixture("downstream_dependency_fault.json")
    before = count()
    result = await run_gala_graph(
        alert=alert,
        evidence_collector=EvidenceCollector(None, None, None),
        llm_provider=DecisionsDownProvider(confidence=0.9),
        bundle=bundle,
        config=GalaConfig(investigation_mode="graph_investigator"),
        tool_registry=ToolRegistry(),
    )
    assert result["status"] == "completed"
    assert count() == before + 1
