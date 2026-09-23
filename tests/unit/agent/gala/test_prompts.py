"""Unit tests for GALA+ LLM prompts, input bounding, and schema contracts."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from aiops_its.agent.gala.bundles import build_diagnostic_bundle
from aiops_its.agent.gala.config import GalaConfig
from aiops_its.agent.gala.graph import (
    build_investigator_prompt,
    build_synthesis_prompt,
    validate_investigator_output,
)
from aiops_its.agent.gala.models import (
    DependencyGraph,
    IncidentSnapshot,
    InvestigatorOutput,
    ServiceKey,
)


def _key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def _snapshot() -> IncidentSnapshot:
    return IncidentSnapshot(
        snapshot_id="snap-prompt-1",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 9, 50, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        metrics=(),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )


def test_investigator_prompt_contains_bundle_and_allowlists() -> None:
    bundle = build_diagnostic_bundle(_snapshot(), _key("geo"))
    allowed_neighbors = ["mongodb", "memcached"]
    messages = build_investigator_prompt(bundle, allowed_neighbors)

    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    user_content = messages[1]["content"]

    assert "Service under investigation: geo" in user_content
    assert "mongodb" in user_content
    assert "memcached" in user_content
    # Does not ask for chain of thought
    assert "chain of thought" not in user_content.lower()


def test_validate_investigator_output_rejects_unknown_evidence_or_neighbor() -> None:
    bundle = build_diagnostic_bundle(_snapshot(), _key("geo"))
    valid_output = InvestigatorOutput(
        service="geo",
        confidence=0.8,
        evidence_summary="OK",
        causal_hypothesis="OK",
        supporting_evidence_ids=[],
        counter_evidence_ids=[],
        missing_information=[],
        next_neighbor_ids=["mongodb"],
    )

    # Allowed neighbor "mongodb"
    assert validate_investigator_output(valid_output, bundle, ["mongodb"]) is True

    # Disallowed neighbor "unknown-service"
    invalid_output = InvestigatorOutput(
        service="geo",
        confidence=0.8,
        evidence_summary="OK",
        causal_hypothesis="OK",
        supporting_evidence_ids=[],
        counter_evidence_ids=[],
        missing_information=[],
        next_neighbor_ids=["unknown-service"],
    )
    assert validate_investigator_output(invalid_output, bundle, ["mongodb"]) is False

    # Disallowed evidence ID
    invalid_ev = InvestigatorOutput(
        service="geo",
        confidence=0.8,
        evidence_summary="OK",
        causal_hypothesis="OK",
        supporting_evidence_ids=["ev-fake-id-12345"],
        counter_evidence_ids=[],
        missing_information=[],
        next_neighbor_ids=["mongodb"],
    )
    assert validate_investigator_output(invalid_ev, bundle, ["mongodb"]) is False
