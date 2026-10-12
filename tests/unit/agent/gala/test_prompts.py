"""Unit tests for GALA+ LLM prompts, input bounding, and schema contracts."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from aiops_its.agent.gala.config import GalaConfig
from aiops_its.agent.gala.graph import (
    build_synthesis_prompt,
)
from aiops_its.agent.gala.models import (
    DependencyGraph,
    IncidentSnapshot,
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
