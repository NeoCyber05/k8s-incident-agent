import pytest
from datetime import datetime, timezone
from pathlib import Path

from k8s_incident_agent.lab.application_catalog import ApplicationCatalog
from k8s_incident_agent.aiopslab_runtime.fleet_models import (
    ObservedTargetState,
    WorkloadStatus,
    EndpointStatus,
    TargetStatus,
    TargetObservation,
)
from k8s_incident_agent.aiopslab_runtime.fleet_controller import ApplicationFleetController


REPO_ROOT = Path(__file__).resolve().parents[3]
APPLICATIONS_PATH = REPO_ROOT / "config" / "lab" / "applications"
TELEMETRY_SOURCES_PATH = REPO_ROOT / "config" / "lab" / "telemetry_sources.yaml"


class FakeApplicationAdapter:
    def __init__(self, ready: bool = True, telemetry_fresh: bool = True):
        self.ready = ready
        self.telemetry_fresh = telemetry_fresh
        self.reconcile_calls = []
        self.observe_calls = []

    async def observe(self, spec):
        self.observe_calls.append(spec.application_id)
        workloads = tuple(WorkloadStatus(name=w, ready=self.ready) for w in spec.health.required_workloads)
        endpoints = (EndpointStatus(name=spec.frontend.service, ready=self.ready),)
        return TargetObservation(
            workloads=workloads,
            endpoints=endpoints,
            telemetry_fresh=self.telemetry_fresh,
            telemetry_observed_at=datetime.now(timezone.utc),
            baseline_success_ratio=1.0 if self.ready else 0.5,
            is_ready=self.ready and self.telemetry_fresh,
            reason_code=None if (self.ready and self.telemetry_fresh) else "WORKLOAD_UNREADY",
        )

    async def reconcile(self, spec, observation):
        self.reconcile_calls.append(spec.application_id)
        workloads = tuple(WorkloadStatus(name=w, ready=True) for w in spec.health.required_workloads)
        endpoints = (EndpointStatus(name=spec.frontend.service, ready=True),)
        return TargetObservation(
            workloads=workloads,
            endpoints=endpoints,
            telemetry_fresh=True,
            telemetry_observed_at=datetime.now(timezone.utc),
            baseline_success_ratio=1.0,
            is_ready=True,
        )


class NoLease:
    async def is_lease_active(self, namespace: str) -> bool:
        return False


class ActiveLease:
    async def is_lease_active(self, namespace: str) -> bool:
        return True


@pytest.fixture
def catalog():
    return ApplicationCatalog.from_directory(APPLICATIONS_PATH, TELEMETRY_SOURCES_PATH)


@pytest.mark.asyncio
async def test_healthy_target_is_observed_without_deploy(catalog):
    adapter = FakeApplicationAdapter(ready=True, telemetry_fresh=True)
    controller = ApplicationFleetController(catalog, adapter, lease_reader=NoLease())
    status = await controller.reconcile_one("hotel-reservation")
    assert status.state is ObservedTargetState.READY
    assert adapter.reconcile_calls == []


@pytest.mark.asyncio
async def test_active_session_suspends_mutating_repair(catalog):
    adapter = FakeApplicationAdapter(ready=False, telemetry_fresh=False)
    controller = ApplicationFleetController(catalog, adapter, lease_reader=ActiveLease())
    status = await controller.reconcile_one("social-network")
    assert status.state is ObservedTargetState.DEGRADED
    assert status.reason_code == "EXPERIMENT_ACTIVE"
    assert adapter.reconcile_calls == []


@pytest.mark.asyncio
async def test_unready_target_triggers_reconcile_and_becomes_ready(catalog):
    adapter = FakeApplicationAdapter(ready=False, telemetry_fresh=True)
    controller = ApplicationFleetController(catalog, adapter, lease_reader=NoLease())
    status = await controller.reconcile_one("hotel-reservation")
    assert "hotel-reservation" in adapter.reconcile_calls
    assert status.state is ObservedTargetState.READY


@pytest.mark.asyncio
async def test_target_isolation_on_failure(catalog):
    class FailingAdapter(FakeApplicationAdapter):
        async def observe(self, spec):
            if spec.application_id == "hotel-reservation":
                raise RuntimeError("k8s connection error on hotel")
            return await super().observe(spec)

    adapter = FailingAdapter(ready=True, telemetry_fresh=True)
    controller = ApplicationFleetController(catalog, adapter, lease_reader=NoLease())
    statuses = await controller.reconcile_all()
    status_map = {s.application_id: s for s in statuses}

    assert status_map["hotel-reservation"].state in (ObservedTargetState.UNKNOWN, ObservedTargetState.DEGRADED)
    assert status_map["hotel-reservation"].reason_code is not None
    assert status_map["social-network"].state is ObservedTargetState.READY


@pytest.mark.asyncio
async def test_controller_list_and_get_status(catalog):
    adapter = FakeApplicationAdapter(ready=True, telemetry_fresh=True)
    controller = ApplicationFleetController(catalog, adapter, lease_reader=NoLease())
    assert controller.list_status() == ()
    assert controller.get_status("hotel-reservation") is None

    await controller.reconcile_all()
    statuses = controller.list_status()
    assert len(statuses) == 2
    assert [s.application_id for s in statuses] == ["hotel-reservation", "social-network"]
    assert controller.get_status("hotel-reservation") is not None
    assert controller.get_status("non-existent") is None



@pytest.mark.asyncio
async def test_observation_failure_is_unknown_and_logged(catalog, caplog):
    class KubeconfigBrokenAdapter(FakeApplicationAdapter):
        async def observe(self, spec):
            raise ValueError("Invalid kube-config file. Expected object with name kind-kind")

    controller = ApplicationFleetController(catalog, KubeconfigBrokenAdapter(), lease_reader=NoLease())
    with caplog.at_level("ERROR"):
        status = await controller.reconcile_one("hotel-reservation")

    assert status.state is ObservedTargetState.UNKNOWN
    assert status.reason_code == "OBSERVATION_FAILED"
    assert "Invalid kube-config file" in caplog.text
