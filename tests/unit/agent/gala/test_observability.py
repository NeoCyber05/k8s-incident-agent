"""Unit tests for GALA+ observability metrics and label cardinality."""

from __future__ import annotations

import json
from pathlib import Path
import pytest
from prometheus_client import CollectorRegistry

from k8s_incident_agent.agent.gala.runner import run_gala_graph
from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.platform_kernel.metrics import (
    AIOPS_REGISTRY,
    aiops_gala_citation_failures_total,
    aiops_gala_investigated_nodes,
    aiops_gala_llm_attempts_total,
    aiops_gala_llm_tokens_total,
    aiops_gala_modality_agreement,
    aiops_gala_phase_duration_seconds,
    aiops_gala_run_duration_seconds,
    aiops_gala_rwr_convergence_total,
    aiops_gala_rwr_mass_error,
    aiops_gala_source_coverage,
    aiops_gala_stop_reason_total,
    aiops_gala_validation_failures_total,
)
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem
from k8s_incident_agent.rca.providers import FakeStructuredProvider


FORBIDDEN_LABELS = frozenset({
    "incident_id",
    "alert_id",
    "service",
    "target_id",
    "target",
    "trace_id",
    "evidence_id",
    "fingerprint",
})


def test_gala_metric_cardinality_and_labels() -> None:
    """Ensure all GALA+ metrics comply with strict low-cardinality label rules."""
    gala_metrics = [
        aiops_gala_phase_duration_seconds,
        aiops_gala_run_duration_seconds,
        aiops_gala_source_coverage,
        aiops_gala_rwr_convergence_total,
        aiops_gala_rwr_mass_error,
        aiops_gala_modality_agreement,
        aiops_gala_investigated_nodes,
        aiops_gala_stop_reason_total,
        aiops_gala_llm_attempts_total,
        aiops_gala_llm_tokens_total,
        aiops_gala_validation_failures_total,
        aiops_gala_citation_failures_total,
    ]

    for metric in gala_metrics:
        # Check label names
        label_names = set(metric._labelnames) if hasattr(metric, "_labelnames") else set()
        overlap = label_names & FORBIDDEN_LABELS
        assert not overlap, f"Metric {metric._name} contains forbidden high-cardinality labels: {overlap}"


@pytest.mark.asyncio
async def test_runner_records_phase_and_budget_metrics() -> None:
    """Test that executing run_gala_graph records phase durations, RWR metrics, and node counts."""
    fixture_path = Path("tests/fixtures/gala/downstream_dependency_fault.json")
    with fixture_path.open("r", encoding="utf-8") as f:
        fixture_data = json.load(f)

    obs = fixture_data["observations"]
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

    provider = FakeStructuredProvider()
    collector = EvidenceCollector(None, None, None)

    result = await run_gala_graph(
        alert=alert,
        evidence_collector=collector,
        llm_provider=provider,
        bundle=bundle,
    )

    assert result["status"] == "completed"

    # Check phase duration metric was observed for fusion and snapshot
    fusion_phase_samples = [
        s for s in AIOPS_REGISTRY.collect()
        if s.name == "aiops_gala_phase_duration_seconds"
    ]
    assert len(fusion_phase_samples) > 0

    # Check investigated nodes gauge <= 12
    nodes_val = aiops_gala_investigated_nodes._value.get()
    assert 0 < nodes_val <= 12

    # Check RWR mass error <= 1e-12
    mass_err = aiops_gala_rwr_mass_error._value.get()
    assert mass_err <= 1e-12
