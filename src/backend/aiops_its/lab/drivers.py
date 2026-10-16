"""``LabRuntimeDriver`` implementations for the Cloud and IoT domains.

``CloudRuntimeDriver`` wraps the existing ``AIOpsLabRuntimeClient`` (the
isolated AIOpsLab Kubernetes runtime service client, unchanged). It never
invents a success the runtime did not report: every ``RuntimeReceipt`` field
is derived from the runtime's own response payload, and a request failure
always becomes an explicit failure code rather than an optimistic default.

``IoTRuntimeDriver`` wraps the Task-3 ``IotRuntimeClient`` session routes.
Release only ever runs after this driver has itself observed a normal
recovery snapshot (never the simulator's own ``/state`` truth) -- it is the
owner-bound confirmation that the fault is actually gone before the session
ownership is given back.

``driver_for`` is a fixed, closed registry: it is impossible to point a lab
run at a driver (and therefore a URL) that was not wired in by this module.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Callable

from aiops_its.its.topology import Topology
from aiops_its.lab.application_catalog import ApplicationCatalog, load_configured_application_catalog
from aiops_its.lab.domain import LabScenario, ObservationSnapshot, ReadinessResult, RuntimeKind, RuntimeReceipt
from aiops_its.lab.iot_runtime_client import IotRuntimeClient
from aiops_its.lab.models import LabRun
from aiops_its.lab.observations import observe_cloud_run, observe_iot_run
from aiops_its.lab.readiness import check_cloud_readiness, check_iot_readiness
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient
from aiops_its.lab.runtime_contracts import LabRuntimeDriver, UnknownRuntimeKindError
from aiops_its.platform_kernel.config import settings
from aiops_its.telemetry.prometheus import PrometheusClientFactory

__all__ = [
    "CloudDriverError",
    "IotDriverError",
    "CloudRuntimeDriver",
    "IotRuntimeDriver",
    "driver_for",
]

DEFAULT_IOT_SESSION_TTL_SECONDS = 900

# aiopslab experiment "phase" vocabulary this driver has evidence for
# (lab/runtime_client.py callers / aiopslab_runtime session models). Anything
# else is reported as-is but never counted as confirmed.
_MUTATION_CONFIRMED_PHASES = frozenset({"FAULT_ACTIVE", "OBSERVING", "RECOVERED", "CANCELLED"})
_RECOVERY_CONFIRMED_PHASES = frozenset({"RECOVERED", "CANCELLED"})
_FAILURE_PHASES = frozenset({"FAILED", "ERROR"})


class CloudDriverError(RuntimeError):
    pass


class IotDriverError(RuntimeError):
    pass


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _receipt_from_experiment_payload(run_id: str, payload: dict[str, Any]) -> RuntimeReceipt:
    """Normalize an AIOpsLab experiment payload without inventing confirmation.

    ``mutation_attempted`` only reflects that the runtime is tracking a
    phase for this run at all; ``mutation_confirmed``/``recovery_confirmed``
    only become true for phases this driver has concrete evidence mean that
    (see the vocabulary above) -- an unrecognized phase stays unconfirmed
    rather than defaulting to success.
    """

    phase = str(payload.get("phase") or "unknown")
    generation = str(payload.get("generation") or payload.get("target_generation") or run_id)
    failure_code = payload.get("failure_code")
    if not failure_code and phase in _FAILURE_PHASES:
        failure_code = phase
    sim_seconds = payload.get("sim_seconds")
    return RuntimeReceipt(
        run_id=run_id,
        generation=generation,
        phase=phase,
        mutation_attempted=phase != "unknown",
        mutation_confirmed=phase in _MUTATION_CONFIRMED_PHASES,
        recovery_confirmed=phase in _RECOVERY_CONFIRMED_PHASES,
        fault_started_at=_parse_iso(payload.get("fault_started_at") or payload.get("started_at")),
        recovered_at=_parse_iso(payload.get("recovered_at")),
        sim_seconds=sim_seconds if isinstance(sim_seconds, (int, float)) else None,
        failure_code=str(failure_code) if failure_code else None,
    )


class CloudRuntimeDriver:
    """Wraps ``AIOpsLabRuntimeClient`` to satisfy ``LabRuntimeDriver`` for Cloud runs."""

    def __init__(
        self,
        runtime_client: AIOpsLabRuntimeClient | None = None,
        application_catalog: ApplicationCatalog | None = None,
        client_factory: PrometheusClientFactory | None = None,
    ) -> None:
        self.runtime_client = runtime_client or AIOpsLabRuntimeClient(settings.AIOPSLAB_RUNTIME_URL)
        self.application_catalog = application_catalog or load_configured_application_catalog()
        self.client_factory = client_factory or PrometheusClientFactory(self.application_catalog.telemetry_sources)

    async def check_readiness(self, scenario: LabScenario) -> ReadinessResult:
        return await check_cloud_readiness(
            scenario, runtime_client=self.runtime_client, application_catalog=self.application_catalog
        )

    async def verify_baseline(self, run: LabRun) -> ObservationSnapshot:
        return await observe_cloud_run(
            run,
            runtime_client=self.runtime_client,
            application_catalog=self.application_catalog,
            client_factory=self.client_factory,
        )

    async def start(self, run: LabRun) -> RuntimeReceipt:
        if run.application_id is None:
            raise CloudDriverError(f"cloud run {run.id!r} has no application_id to start an experiment for")
        payload = await self.runtime_client.start_experiment(
            {
                "lab_run_id": run.id,
                "application_id": run.application_id,
                "problem_id": run.problem_id,
                "target_generation": run.target_generation,
                "namespace": run.namespace,
                "timeout_seconds": run.alert_timeout_seconds,
            }
        )
        return _receipt_from_experiment_payload(run.id, payload)

    async def status(self, run: LabRun) -> RuntimeReceipt:
        payload = await self.runtime_client.get_experiment(run.id)
        return _receipt_from_experiment_payload(run.id, payload)

    async def recover(self, run: LabRun) -> RuntimeReceipt:
        payload = await self.runtime_client.recover_experiment(run.id)
        return _receipt_from_experiment_payload(run.id, payload)

    async def renew(self, run: LabRun) -> None:
        # The AIOpsLab experiment lease lifecycle is managed by the runtime
        # itself (ExperimentManager); there is no separate renew call to make.
        return None

    async def release(self, run: LabRun) -> None:
        # Cancel confirms/releases the runtime's own lease lifecycle for this run.
        await self.runtime_client.cancel_experiment(run.id)


def _default_topology_provider() -> Topology:
    from aiops_its.its.topology import load_configured_topology

    return load_configured_topology()


class IotRuntimeDriver:
    """Wraps the Task-3 simulator session routes to satisfy ``LabRuntimeDriver`` for IoT runs."""

    def __init__(
        self,
        iot_client: IotRuntimeClient | None = None,
        topology_provider: Callable[[], Topology] = _default_topology_provider,
        prometheus_client: Any | None = None,
        alertmanager_url: str | None = None,
        default_ttl_seconds: int = DEFAULT_IOT_SESSION_TTL_SECONDS,
    ) -> None:
        self.iot_client = iot_client or IotRuntimeClient(
            settings.ITS_SIMULATOR_URL, os.getenv("ITS_SIMULATOR_TOKEN", "")
        )
        self.topology_provider = topology_provider
        self.prometheus_client = prometheus_client
        self.alertmanager_url = alertmanager_url
        self.default_ttl_seconds = default_ttl_seconds

    async def check_readiness(self, scenario: LabScenario) -> ReadinessResult:
        topology = self.topology_provider()
        return await check_iot_readiness(
            scenario,
            topology=topology,
            prometheus_client=self.prometheus_client,
            alertmanager_url=self.alertmanager_url,
        )

    async def verify_baseline(self, run: LabRun) -> ObservationSnapshot:
        return await observe_iot_run(run, prometheus_client=self.prometheus_client, topology=self.topology_provider())

    async def start(self, run: LabRun) -> RuntimeReceipt:
        from aiops_its.lab.runner import load_configured_lab_catalog

        scenario = load_configured_lab_catalog().get_scenario(run.suite_id, run.scenario_id)
        # Previously queued runs stored the public problem ID instead of the dispatch name.
        dispatch = scenario.simulator_scenario if run.problem_id == scenario.public_metadata.problem_id else run.problem_id
        return await self.iot_client.start(run.id, dispatch, run.target_id, self.default_ttl_seconds)

    async def status(self, run: LabRun) -> RuntimeReceipt:
        return await self.iot_client.status(run.id)

    async def recover(self, run: LabRun) -> RuntimeReceipt:
        generation = self._require_generation(run)
        return await self.iot_client.recover(run.id, generation)

    async def renew(self, run: LabRun) -> None:
        generation = self._require_generation(run)
        await self.iot_client.renew(run.id, generation, self.default_ttl_seconds)

    async def release(self, run: LabRun) -> None:
        generation = self._require_generation(run)
        # Release only after *this driver* has itself observed a normal
        # recovery snapshot -- never the simulator's own /state truth, and
        # never just because the caller asked to move on.
        snapshot = await observe_iot_run(run, prometheus_client=self.prometheus_client, topology=self.topology_provider())
        if not snapshot.normal:
            raise IotDriverError(
                f"run {run.id!r} cannot release the simulator session before an observed-normal "
                "recovery snapshot"
            )
        await self.iot_client.release(run.id, generation)

    @staticmethod
    def _require_generation(run: LabRun) -> str:
        if not run.runtime_session_id:
            raise IotDriverError(f"run {run.id!r} has no simulator session generation to act on")
        return run.runtime_session_id


_DRIVER_FACTORIES: dict[RuntimeKind, Callable[[], LabRuntimeDriver]] = {
    "aiopslab": CloudRuntimeDriver,
    "its_simulator": IotRuntimeDriver,
}


def driver_for(runtime_kind: RuntimeKind) -> LabRuntimeDriver:
    """Resolve ``runtime_kind`` through the fixed in-process driver registry.

    There is no path from a run/scenario/request field to a URL here: the
    registry is a closed, hard-coded mapping built at import time.
    """

    try:
        factory = _DRIVER_FACTORIES[runtime_kind]
    except KeyError as exc:
        raise UnknownRuntimeKindError(f"no lab runtime driver registered for {runtime_kind!r}") from exc
    return factory()
