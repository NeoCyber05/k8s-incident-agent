"""Unit tests for OperationalTargetResolver and Target models."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
import pytest

from k8s_incident_agent.targets.client import TargetRuntimeClient
from k8s_incident_agent.targets.models import (
    OperationalTargetContext,
    OperationalTargetNotFound,
    OperationalTargetSummary,
    TargetNotFoundError,
)
from k8s_incident_agent.targets.resolver import OperationalTargetResolver


@pytest.mark.asyncio
async def test_resolver_combines_catalogue_and_observation():
    mock_client = AsyncMock(spec=TargetRuntimeClient)
    now = datetime.now(timezone.utc)
    mock_client.get_application.return_value = {
        "application_id": "hotel-reservation",
        "cluster": "kind-kind",
        "namespace": "test-hotel-reservation",
        "state": "READY",
        "checked_at": now.isoformat(),
        "target_generation": "generation-42",
        "workloads": [{"name": "frontend", "ready": True}],
        "endpoints": [{"name": "frontend", "ready": True}],
    }

    resolver = OperationalTargetResolver(runtime_client=mock_client)
    context = await resolver.resolve("hotel-reservation")

    assert isinstance(context, OperationalTargetContext)
    assert context.target_id == "hotel-reservation"
    assert context.application_id == "hotel-reservation"
    assert context.namespace == "test-hotel-reservation"
    assert context.telemetry_source_id == "aiopslab-cluster"
    assert context.observed_state == "READY"
    assert context.target_generation == "generation-42"
    assert context.allowed_operations == frozenset({"inspect", "start_scenario", "recover"})
    assert str(context.frontend_url).startswith("http://127.0.0.1:32010")


@pytest.mark.asyncio
async def test_unknown_target_does_not_fall_back():
    resolver = OperationalTargetResolver()
    with pytest.raises(OperationalTargetNotFound):
        await resolver.resolve("missing-non-existent-target")

    with pytest.raises(TargetNotFoundError):
        await resolver.resolve("another-missing-target")


@pytest.mark.asyncio
async def test_resolver_rejects_future_timestamp():
    mock_client = AsyncMock(spec=TargetRuntimeClient)
    future_time = datetime.now(timezone.utc) + timedelta(minutes=10)
    mock_client.get_application.return_value = {
        "application_id": "hotel-reservation",
        "namespace": "test-hotel-reservation",
        "state": "READY",
        "checked_at": future_time.isoformat(),
    }

    resolver = OperationalTargetResolver(runtime_client=mock_client)
    with pytest.raises(ValueError, match="future"):
        await resolver.resolve("hotel-reservation")


@pytest.mark.asyncio
async def test_resolver_handles_degraded_target():
    mock_client = AsyncMock(spec=TargetRuntimeClient)
    now = datetime.now(timezone.utc)
    mock_client.get_application.return_value = {
        "application_id": "social-network",
        "namespace": "test-social-network",
        "state": "DEGRADED",
        "checked_at": now.isoformat(),
    }

    resolver = OperationalTargetResolver(runtime_client=mock_client)
    context = await resolver.resolve("social-network")

    assert context.observed_state == "DEGRADED"
    assert context.allowed_operations == frozenset({"inspect", "recover"})


@pytest.mark.asyncio
async def test_resolver_list_targets():
    mock_client = AsyncMock(spec=TargetRuntimeClient)
    now = datetime.now(timezone.utc)
    mock_client.list_applications.return_value = [
        {
            "application_id": "hotel-reservation",
            "state": "READY",
            "checked_at": now.isoformat(),
        },
        {
            "application_id": "social-network",
            "state": "DEGRADED",
            "checked_at": now.isoformat(),
        },
    ]

    resolver = OperationalTargetResolver(runtime_client=mock_client)
    targets = await resolver.list_targets()

    assert len(targets) >= 2
    app_ids = {t.application_id for t in targets}
    assert "hotel-reservation" in app_ids
    assert "social-network" in app_ids
    for t in targets:
        assert isinstance(t, OperationalTargetSummary)
