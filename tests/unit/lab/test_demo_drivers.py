"""Unit tests for LabRuntimeDriver protocol, cloud driver, and readiness."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from k8s_incident_agent.lab.domain import LabScenario
from k8s_incident_agent.lab.readiness import check_cloud_readiness
from k8s_incident_agent.lab.drivers import CloudRuntimeDriver, driver_for
from k8s_incident_agent.lab.runtime_client import AIOpsLabRuntimeError
from k8s_incident_agent.lab.runtime_contracts import LabRuntimeDriver, UnknownRuntimeKindError


# ---------------------------------------------------------------------------
# Cloud readiness: fails on DEGRADED / unreadable target, never exception->true.
# ---------------------------------------------------------------------------


@dataclass
class _FakeCloudRuntimeClient:
    readiness_payload: dict | None = None
    readiness_error: Exception | None = None
    target_status: dict | None = None
    target_status_error: Exception | None = None

    async def readiness(self) -> dict:
        if self.readiness_error is not None:
            raise self.readiness_error
        return self.readiness_payload or {}

    async def get_target_status(self, application_id: str) -> dict:
        if self.target_status_error is not None:
            raise self.target_status_error
        return self.target_status or {}


@dataclass
class _FakeApplication:
    application_id: str = "hotel-reservation"


@dataclass
class _FakeApplicationCatalog:
    application: _FakeApplication = field(default_factory=_FakeApplication)

    def get(self, application_id: str) -> _FakeApplication:
        return self.application


def _cloud_scenario(**overrides) -> LabScenario:
    data = {
        "suite_id": "aiopslab",
        "scenario_id": "hotel-misconfig",
        "public_metadata": {
            "name": "scenario",
            "application": "Shop",
            "problem_id": "misconfig-1",
            "service": "checkout",
            "environment": "production",
            "severity": "critical",
            "description": "Checkout fails.",
            "fault_type": "misconfig",
            "phase": "Detection / RCA",
        },
        "execution_mode": "telemetry",
        "signal_family": "metrics_and_logs",
        "application_id": "hotel-reservation",
        "expected_root_cause": "database endpoint misconfigured",
    }
    data.update(overrides)
    return LabScenario.model_validate(data)


@pytest.mark.asyncio
async def test_cloud_readiness_succeeds_when_runtime_and_target_ready() -> None:
    scenario = _cloud_scenario()
    client = _FakeCloudRuntimeClient(
        readiness_payload={"ready": True, "runtime": True, "kubernetes": True},
        target_status={"state": "READY"},
    )
    result = await check_cloud_readiness(scenario, runtime_client=client, application_catalog=_FakeApplicationCatalog())
    assert result.ready is True


@pytest.mark.asyncio
async def test_cloud_readiness_fails_on_degraded_target() -> None:
    scenario = _cloud_scenario()
    client = _FakeCloudRuntimeClient(
        readiness_payload={"ready": True, "runtime": True, "kubernetes": True},
        target_status={"state": "DEGRADED"},
    )
    result = await check_cloud_readiness(scenario, runtime_client=client, application_catalog=_FakeApplicationCatalog())
    assert result.ready is False
    target_check = next(check for check in result.checks if check.key == "target_state")
    assert target_check.met is False


@pytest.mark.asyncio
async def test_cloud_readiness_fails_on_unreadable_target_status_without_raising() -> None:
    scenario = _cloud_scenario()
    client = _FakeCloudRuntimeClient(
        readiness_payload={"ready": True, "runtime": True, "kubernetes": True},
        target_status_error=AIOpsLabRuntimeError("boom", code="RUNTIME_TIMEOUT"),
    )
    result = await check_cloud_readiness(scenario, runtime_client=client, application_catalog=_FakeApplicationCatalog())
    assert result.ready is False
    target_check = next(check for check in result.checks if check.key == "target_state")
    assert target_check.met is False
    assert "boom" in target_check.message


@pytest.mark.asyncio
async def test_cloud_readiness_missing_runtime_dependency_is_false_with_explanation_not_exception() -> None:
    scenario = _cloud_scenario()
    client = _FakeCloudRuntimeClient(readiness_error=AIOpsLabRuntimeError("unreachable", code="RUNTIME_UNREACHABLE"))
    result = await check_cloud_readiness(scenario, runtime_client=client, application_catalog=_FakeApplicationCatalog())
    assert result.ready is False
    assert result.checks[0].met is False
    assert result.checks[0].message


@pytest.mark.asyncio
async def test_cloud_readiness_fails_when_kubernetes_down() -> None:
    scenario = _cloud_scenario()
    client = _FakeCloudRuntimeClient(
        readiness_payload={"ready": False, "runtime": True, "kubernetes": False},
        target_status={"state": "READY"},
    )
    result = await check_cloud_readiness(scenario, runtime_client=client, application_catalog=_FakeApplicationCatalog())
    assert result.ready is False
    k8s_check = next(check for check in result.checks if check.key == "kubernetes_reachable")
    assert k8s_check.met is False


# ---------------------------------------------------------------------------
# driver_for: fixed, closed registry.
# ---------------------------------------------------------------------------


def test_driver_for_cloud_returns_cloud_runtime_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "k8s_incident_agent.lab.drivers.load_configured_application_catalog",
        lambda: _FakeApplicationCatalogWithSources(),
    )
    driver = driver_for("aiopslab")
    assert isinstance(driver, CloudRuntimeDriver)
    assert isinstance(driver, LabRuntimeDriver)


def test_driver_for_unknown_kind_raises() -> None:
    with pytest.raises(UnknownRuntimeKindError):
        driver_for("not_a_real_kind")  # type: ignore[arg-type]


class _FakeApplicationCatalogWithSources:
    class _Sources:
        pass

    telemetry_sources = _Sources()
