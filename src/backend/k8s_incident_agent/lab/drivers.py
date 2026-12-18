"""``LabRuntimeDriver`` implementations for the Cloud/Kubernetes domain.

``CloudRuntimeDriver`` wraps the existing ``AIOpsLabRuntimeClient`` (the
isolated AIOpsLab Kubernetes runtime service client, unchanged). It never
invents a success the runtime did not report: every ``RuntimeReceipt`` field
is derived from the runtime's own response payload, and a request failure
always becomes an explicit failure code rather than an optimistic default.

``driver_for`` is a fixed, closed registry: it is impossible to point a lab
run at a driver (and therefore a URL) that was not wired in by this module.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from k8s_incident_agent.lab.application_catalog import ApplicationCatalog, load_configured_application_catalog
from k8s_incident_agent.lab.domain import LabScenario, ObservationSnapshot, ReadinessResult, RuntimeKind, RuntimeReceipt
from k8s_incident_agent.lab.models import LabRun
from k8s_incident_agent.lab.observations import observe_cloud_run
from k8s_incident_agent.lab.readiness import check_cloud_readiness
from k8s_incident_agent.lab.runtime_client import AIOpsLabRuntimeClient
from k8s_incident_agent.lab.runtime_contracts import LabRuntimeDriver, UnknownRuntimeKindError
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.telemetry.prometheus import PrometheusClientFactory

__all__ = [
    "CloudDriverError",
    "CloudRuntimeDriver",
    "driver_for",
]

# aiopslab experiment "phase" vocabulary this driver has evidence for
# (lab/runtime_client.py callers / aiopslab_runtime session models). Anything
# else is reported as-is but never counted as confirmed.
_MUTATION_CONFIRMED_PHASES = frozenset({"FAULT_ACTIVE", "OBSERVING", "RECOVERED", "CANCELLED"})
_RECOVERY_CONFIRMED_PHASES = frozenset({"RECOVERED", "CANCELLED"})
_FAILURE_PHASES = frozenset({"FAILED", "ERROR"})


class CloudDriverError(RuntimeError):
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


_DRIVER_FACTORIES: dict[RuntimeKind, Callable[[], LabRuntimeDriver]] = {
    "aiopslab": CloudRuntimeDriver,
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
