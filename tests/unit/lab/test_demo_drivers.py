"""Unit tests for Task 4: LabRuntimeDriver protocol, drivers, readiness, IoT client.

Covers: Cloud readiness failing on a DEGRADED/unreadable target, IoT
readiness succeeding independent of Kubernetes, resolve_iot_target's
simulator-only/capability matching, the IoT HTTP client's error-code mapping
(including an ambiguous timeout), and driver_for's closed registry.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx
import pytest

from aiops_its.its.catalog import DeviceTypeSpec, MetricSpec
from aiops_its.its.topology import Topology, TopologyNode
from aiops_its.lab.domain import LabScenario, TargetRef
from aiops_its.lab.drivers import CloudRuntimeDriver, IotDriverError, IotRuntimeDriver, driver_for
from aiops_its.lab.iot_runtime_client import IotRuntimeAmbiguousError, IotRuntimeClient, IotRuntimeError
from aiops_its.lab.models import LabRun
from aiops_its.lab.readiness import check_cloud_readiness, check_iot_readiness, resolve_iot_target
from aiops_its.lab.runtime_client import AIOpsLabRuntimeError
from aiops_its.lab.runtime_contracts import LabRuntimeDriver, UnknownRuntimeKindError
from aiops_its.telemetry.prometheus import PrometheusQueryError


# ---------------------------------------------------------------------------
# Fixtures: a small topology with camera devices and a cabinet.
# ---------------------------------------------------------------------------


_CAMERA_TYPE = DeviceTypeSpec(
    code="camera",
    label_vi="Camera",
    icon="cctv",
    poe_watts=9.5,
    allowed_actions=("reboot_device", "reset_poe_port"),
    metrics=(
        MetricSpec(key="bitrate", label_vi="Bitrate", unit="kbps", direction="below", warning=800, critical=400),
    ),
    builtin=True,
)
_SENSOR_TYPE_NO_ACTIONS = DeviceTypeSpec(
    code="sensor_readonly",
    label_vi="Sensor",
    icon="radio",
    poe_watts=3.5,
    allowed_actions=(),
    metrics=(),
    builtin=False,
)


def _topology() -> Topology:
    nodes = {
        "site-1": TopologyNode(id="site-1", kind="site", site_id="site-1", attributes={"telemetry_source": "simulator"}),
        "site-2": TopologyNode(id="site-2", kind="site", site_id="site-2", attributes={"telemetry_source": "real"}),
        "cabinet-1": TopologyNode(id="cabinet-1", kind="cabinet", site_id="site-1", parents=("site-1",)),
        "CAM-01": TopologyNode(
            id="CAM-01", kind="device", site_id="site-1", parents=("cabinet-1",),
            device_type="camera", type_spec=_CAMERA_TYPE,
        ),
        "CAM-02": TopologyNode(
            id="CAM-02", kind="device", site_id="site-1", parents=("cabinet-1",),
            device_type="camera", type_spec=_CAMERA_TYPE,
        ),
        "SENSOR-RO-01": TopologyNode(
            id="SENSOR-RO-01", kind="device", site_id="site-1", parents=("cabinet-1",),
            device_type="sensor_readonly", type_spec=_SENSOR_TYPE_NO_ACTIONS,
        ),
        "CAM-REAL-01": TopologyNode(
            id="CAM-REAL-01", kind="device", site_id="site-2", parents=(),
            device_type="camera", type_spec=_CAMERA_TYPE,
        ),
    }
    return Topology(nodes, {"camera": _CAMERA_TYPE, "sensor_readonly": _SENSOR_TYPE_NO_ACTIONS})


def _iot_scenario(target_ref: TargetRef, **overrides) -> LabScenario:
    data = {
        "suite_id": "iot-suite",
        "scenario_id": "device-offline",
        "public_metadata": {
            "name": "scenario",
            "application": "Field Cabinet",
            "problem_id": "device-offline-1",
            "service": "cabinet-1",
            "environment": "production",
            "severity": "critical",
            "description": "Camera goes offline.",
            "fault_type": "device_offline",
            "phase": "Detection / RCA",
        },
        "execution_mode": "telemetry",
        "signal_family": "metrics_and_logs",
        "domain": "iot",
        "runtime_kind": "its_simulator",
        "target_ref": target_ref,
        "simulator_scenario": "camera_fail",
        "expected_alert_names": ("device_offline",),
        "expected_root_cause": "camera power failed",
    }
    data.update(overrides)
    return LabScenario.model_validate(data)


# ---------------------------------------------------------------------------
# resolve_iot_target
# ---------------------------------------------------------------------------


def test_resolve_iot_target_picks_stable_lexicographically_smallest_match() -> None:
    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", device_type="camera"))

    resolved = resolve_iot_target(scenario, topology)

    assert resolved == "CAM-01"
    # Calling again must return the same node -- deterministic/stable selection.
    assert resolve_iot_target(scenario, topology) == "CAM-01"


def test_resolve_iot_target_matches_metric_capability() -> None:
    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", device_type="camera", metric="bitrate"))
    assert resolve_iot_target(scenario, topology) == "CAM-01"


def test_resolve_iot_target_accepts_passive_simulator_sensor() -> None:
    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", device_type="sensor_readonly"))
    assert resolve_iot_target(scenario, topology) == "SENSOR-RO-01"


def test_resolve_iot_target_rejects_real_hardware_backed_site() -> None:
    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", node_id="CAM-REAL-01"))
    assert resolve_iot_target(scenario, topology) is None


def test_resolve_iot_target_pinned_node_id_must_still_satisfy_constraints() -> None:
    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", node_id="CAM-01", device_type="camera"))
    assert resolve_iot_target(scenario, topology) == "CAM-01"

    mismatched = _iot_scenario(TargetRef(kind="device", node_id="CAM-01", metric="does_not_exist"))
    assert resolve_iot_target(mismatched, topology) is None


def test_resolve_iot_target_returns_none_without_target_ref() -> None:
    topology = _topology()
    scenario = LabScenario.model_validate(
        {
            "suite_id": "cloud-suite",
            "scenario_id": "no-target",
            "public_metadata": {
                "name": "scenario",
                "application": "Shop",
                "problem_id": "no-target-1",
                "service": "checkout",
                "environment": "production",
                "severity": "critical",
                "description": "No target_ref at all.",
                "fault_type": "misconfig",
                "phase": "Detection / RCA",
            },
            "execution_mode": "fixture",
            "signal_family": "metrics_and_logs",
            "log_type": "application_json",
            "fixture_observations": {"metrics": [{"name": "m", "value": 1.0}]},
            "expected_root_cause": "n/a",
        }
    )
    assert resolve_iot_target(scenario, topology) is None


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
# IoT readiness: independent of Kubernetes entirely.
# ---------------------------------------------------------------------------


class _FakeIotPrometheusClient:
    def __init__(self, *, targets_payload: list[dict] | None = None, targets_error: Exception | None = None) -> None:
        self._targets_payload = targets_payload if targets_payload is not None else []
        self._targets_error = targets_error

    async def targets(self) -> list[dict]:
        if self._targets_error is not None:
            raise self._targets_error
        return self._targets_payload


def _all_jobs_up() -> list[dict]:
    return [
        {"labels": {"job": "its-devices"}, "health": "up"},
        {"labels": {"job": "aiops-its-rca-worker"}, "health": "up"},
    ]


@pytest.mark.asyncio
async def test_iot_readiness_succeeds_with_kubernetes_down_when_its_own_dependencies_are_met(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IoT readiness never even asks about Kubernetes/AIOpsLab -- a Cloud-side
    outage must not block an IoT scenario."""

    async def _always_ready(url, *, key, label):
        from aiops_its.lab.domain import CheckResult

        return CheckResult(key=key, met=True, message=f"{label} ready")

    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", _always_ready)

    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", device_type="camera"))
    client = _FakeIotPrometheusClient(targets_payload=_all_jobs_up())

    result = await check_iot_readiness(scenario, topology=topology, prometheus_client=client, alertmanager_url="http://alertmanager.test")

    assert result.ready is True
    assert not any(check.key.startswith("kubernetes") for check in result.checks)


@pytest.mark.asyncio
async def test_iot_readiness_fails_with_explanation_when_scrape_job_missing() -> None:
    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", device_type="camera"))
    client = _FakeIotPrometheusClient(targets_payload=[])

    async def _ready_but_not_checked(url, *, key, label):
        from aiops_its.lab.domain import CheckResult

        return CheckResult(key=key, met=True, message="ok")

    result = await check_iot_readiness(scenario, topology=topology, prometheus_client=client, alertmanager_url="http://alertmanager.test")

    assert result.ready is False
    devices_check = next(check for check in result.checks if check.key == "scrape_job_its-devices")
    assert devices_check.met is False
    assert "its-devices" in devices_check.message


@pytest.mark.asyncio
async def test_iot_readiness_missing_prometheus_target_query_is_false_not_exception() -> None:
    topology = _topology()
    scenario = _iot_scenario(TargetRef(kind="device", device_type="camera"))
    client = _FakeIotPrometheusClient(targets_error=PrometheusQueryError("prometheus down"))

    result = await check_iot_readiness(scenario, topology=topology, prometheus_client=client, alertmanager_url="http://alertmanager.test")

    assert result.ready is False
    assert all(check.met is False for check in result.checks if check.key.startswith("scrape_job"))


# ---------------------------------------------------------------------------
# IotRuntimeClient: error-code mapping, including ambiguous timeout.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_iot_runtime_client_maps_conflict_to_explicit_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": {"code": "SIMULATOR_BUSY"}})

    client = IotRuntimeClient("http://simulator.test", "token", transport=httpx.MockTransport(handler))
    with pytest.raises(IotRuntimeError) as error:
        await client.start("run-1", "camera_fail", None, 900)
    assert error.value.code == "IOT_RUNTIME_CONFLICT"


@pytest.mark.asyncio
async def test_iot_runtime_client_maps_not_found_to_explicit_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "no session"})

    client = IotRuntimeClient("http://simulator.test", "token", transport=httpx.MockTransport(handler))
    with pytest.raises(IotRuntimeError) as error:
        await client.status("run-1")
    assert error.value.code == "IOT_RUNTIME_NOT_FOUND"


@pytest.mark.asyncio
async def test_iot_runtime_client_timeout_is_ambiguous_not_success_or_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    client = IotRuntimeClient("http://simulator.test", "token", transport=httpx.MockTransport(handler))
    with pytest.raises(IotRuntimeAmbiguousError) as error:
        await client.start("run-1", "camera_fail", None, 900)
    assert error.value.code == "IOT_RUNTIME_TIMEOUT"


@pytest.mark.asyncio
async def test_iot_runtime_client_keeps_token_out_of_the_exception_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-simulator-token") == "super-secret"
        return httpx.Response(401, json={"detail": "auth failed"})

    client = IotRuntimeClient("http://simulator.test", "super-secret", transport=httpx.MockTransport(handler))
    with pytest.raises(IotRuntimeError) as error:
        await client.status("run-1")
    assert error.value.code == "IOT_RUNTIME_AUTH_FAILED"
    assert "super-secret" not in str(error.value)


@pytest.mark.asyncio
async def test_iot_runtime_client_round_trips_receipt_fields() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "run_id": "run-1",
                "generation": "1-1",
                "phase": "active",
                "mutation_attempted": True,
                "mutation_confirmed": True,
                "recovery_confirmed": False,
                "fault_started_at": "2026-01-01T00:00:00+00:00",
                "recovered_at": None,
                "sim_seconds": 12.5,
                "failure_code": None,
            },
        )

    client = IotRuntimeClient("http://simulator.test", "token", transport=httpx.MockTransport(handler))
    receipt = await client.start("run-1", "camera_fail", None, 900)
    assert receipt.run_id == "run-1"
    assert receipt.mutation_confirmed is True


# ---------------------------------------------------------------------------
# IotRuntimeDriver: release gated on an observed-normal recovery snapshot.
# ---------------------------------------------------------------------------


def _iot_run(**overrides) -> LabRun:
    values = dict(
        suite_id="iot-demo",
        scenario_id="camera_stream_hang",
        application_id=None,
        problem_id="camera_fail",
        namespace=None,
        telemetry_source="its-devices",
        environment="development",
        execution_mode="telemetry",
        domain="iot",
        runtime_kind="its_simulator",
        target_kind="device",
        target_id="CAM-01",
        scope_key="its_simulator:global",
    )
    values.update(overrides)
    return LabRun.create(**values)


@pytest.mark.asyncio
async def test_iot_driver_release_requires_generation() -> None:
    driver = IotRuntimeDriver(iot_client=object(), prometheus_client=None)
    run = _iot_run()
    with pytest.raises(IotDriverError):
        await driver.release(run)


@pytest.mark.asyncio
async def test_iot_driver_release_rejects_when_snapshot_not_normal(monkeypatch: pytest.MonkeyPatch) -> None:
    from aiops_its.lab.domain import ObservationSnapshot
    from datetime import datetime, timezone

    class _NeverReleasedIotClient:
        async def release(self, run_id: str, generation: str) -> None:
            raise AssertionError("release must not be called before a normal snapshot is observed")

    async def _not_normal(run, *, prometheus_client=None, now=None, topology=None):
        return ObservationSnapshot(
            captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc), samples=(), complete=False, normal=False
        )

    monkeypatch.setattr("aiops_its.lab.drivers.observe_iot_run", _not_normal)

    driver = IotRuntimeDriver(iot_client=_NeverReleasedIotClient())
    run = _iot_run(runtime_session_id="1-1")
    with pytest.raises(IotDriverError):
        await driver.release(run)


# ---------------------------------------------------------------------------
# driver_for: fixed, closed registry.
# ---------------------------------------------------------------------------


def test_driver_for_cloud_returns_cloud_runtime_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "aiops_its.lab.drivers.load_configured_application_catalog",
        lambda: _FakeApplicationCatalogWithSources(),
    )
    driver = driver_for("aiopslab")
    assert isinstance(driver, CloudRuntimeDriver)
    assert isinstance(driver, LabRuntimeDriver)


def test_driver_for_iot_returns_iot_runtime_driver() -> None:
    driver = driver_for("its_simulator")
    assert isinstance(driver, IotRuntimeDriver)
    assert isinstance(driver, LabRuntimeDriver)


def test_driver_for_unknown_kind_raises() -> None:
    with pytest.raises(UnknownRuntimeKindError):
        driver_for("not_a_real_kind")  # type: ignore[arg-type]


class _FakeApplicationCatalogWithSources:
    class _Sources:
        pass

    telemetry_sources = _Sources()
