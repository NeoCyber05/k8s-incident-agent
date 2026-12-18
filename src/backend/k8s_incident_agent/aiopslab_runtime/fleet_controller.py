"""Application Fleet Controller for observe-first, lease-gated reconciliation."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from k8s_incident_agent.lab.application_catalog import ApplicationCatalog, LabApplication
from k8s_incident_agent.aiopslab_runtime.application_adapter import ApplicationAdapter
from k8s_incident_agent.aiopslab_runtime.fleet_models import (
    ObservedTargetState,
    TargetObservation,
    TargetStatus,
)

logger = logging.getLogger("k8s_incident_agent.aiopslab_runtime.controller")


@runtime_checkable
class LeaseReader(Protocol):
    """Protocol for reading active Kubernetes experiment lease status."""

    async def is_lease_active(self, namespace: str) -> bool:
        """Check whether an active Scenario Session lease exists in the namespace."""
        ...


class NoLeaseReader:
    """Default lease reader indicating no lease is active."""

    async def is_lease_active(self, namespace: str) -> bool:
        return False


class KubernetesLeaseReader:
    """Kubernetes Lease reader checking coordinate.k8s.io lease in target namespace."""

    def __init__(self, kubectl: Any = None) -> None:
        self._kubectl = kubectl

    def _get_kubectl(self) -> Any:
        if self._kubectl is None:
            from aiopslab.service.kubectl import KubeCtl

            self._kubectl = KubeCtl()
        return self._kubectl

    async def is_lease_active(self, namespace: str) -> bool:
        return await asyncio.to_thread(self._check_lease_sync, namespace)

    def _check_lease_sync(self, namespace: str) -> bool:
        try:
            kubectl = self._get_kubectl()
            res = kubectl.exec_command(
                f"kubectl get lease aiopslab-experiment-lease -n {namespace} -o json"
            )
            if res and "not found" not in res.lower() and "error" not in res.lower():
                return True
        except Exception:
            pass
        return False


class ApplicationFleetController:
    """Reconciles target applications observing before mutating, respecting leases, and isolating errors."""

    def __init__(
        self,
        catalog: ApplicationCatalog,
        adapter: ApplicationAdapter,
        lease_reader: LeaseReader | None = None,
    ) -> None:
        self.catalog = catalog
        self.adapter = adapter
        self.lease_reader = lease_reader or NoLeaseReader()
        self._statuses: dict[str, TargetStatus] = {}
        self._lock = asyncio.Lock()

    def list_status(self) -> tuple[TargetStatus, ...]:
        """Return immutable snapshots of all current target statuses."""
        sorted_keys = sorted(self._statuses.keys())
        return tuple(self._statuses[k] for k in sorted_keys)

    def get_status(self, application_id: str) -> TargetStatus | None:
        """Get status for a single target application."""
        return self._statuses.get(application_id)

    async def reconcile_all(self) -> tuple[TargetStatus, ...]:
        """Reconcile all enabled targets with per-target failure isolation."""
        async with self._lock:
            for application in self.catalog.list_applications():
                try:
                    await self._reconcile_target(application)
                except Exception as exc:
                    logger.error(
                        f"Error reconciling target {application.application_id}: {exc}",
                        exc_info=True,
                    )
                    self._statuses[application.application_id] = TargetStatus(
                        application_id=application.application_id,
                        cluster=application.cluster,
                        namespace=application.namespace,
                        state=ObservedTargetState.UNKNOWN,
                        reason_code="RECONCILIATION_EXCEPTION",
                        checked_at=datetime.now(timezone.utc),
                        telemetry_observed_at=None,
                        workloads=(),
                        endpoints=(),
                    )
            return self.list_status()

    async def reconcile_one(self, application_id: str) -> TargetStatus:
        """Reconcile a single target application."""
        async with self._lock:
            application = self.catalog.get(application_id)
            return await self._reconcile_target(application)

    async def _reconcile_target(self, spec: LabApplication) -> TargetStatus:
        now = datetime.now(timezone.utc)

        if not spec.enabled:
            status = TargetStatus(
                application_id=spec.application_id,
                cluster=spec.cluster,
                namespace=spec.namespace,
                state=ObservedTargetState.DEGRADED,
                reason_code="DISABLED",
                checked_at=now,
                telemetry_observed_at=None,
                workloads=(),
                endpoints=(),
            )
            self._statuses[spec.application_id] = status
            return status

        # 1. Experiment Lease Gating: if lease is active, suspend mutating repair
        lease_active = False
        try:
            lease_active = await self.lease_reader.is_lease_active(spec.namespace)
        except Exception as exc:
            logger.warning(f"Failed to check lease for {spec.namespace}: {exc}")

        if lease_active:
            try:
                obs = await self.adapter.observe(spec)
                status = TargetStatus(
                    application_id=spec.application_id,
                    cluster=spec.cluster,
                    namespace=spec.namespace,
                    state=ObservedTargetState.DEGRADED,
                    reason_code="EXPERIMENT_ACTIVE",
                    checked_at=now,
                    telemetry_observed_at=obs.telemetry_observed_at,
                    workloads=obs.workloads,
                    endpoints=obs.endpoints,
                )
            except Exception as exc:
                status = TargetStatus(
                    application_id=spec.application_id,
                    cluster=spec.cluster,
                    namespace=spec.namespace,
                    state=ObservedTargetState.DEGRADED,
                    reason_code="EXPERIMENT_ACTIVE",
                    checked_at=now,
                    telemetry_observed_at=None,
                    workloads=(),
                    endpoints=(),
                )
            self._statuses[spec.application_id] = status
            return status

        # 2. Observe-first: read current health
        try:
            observation = await self.adapter.observe(spec)
        except Exception as exc:
            # Observation failure says nothing about target health, so report UNKNOWN.
            logger.error(f"Observation failed for {spec.application_id}: {exc}", exc_info=True)
            status = TargetStatus(
                application_id=spec.application_id,
                cluster=spec.cluster,
                namespace=spec.namespace,
                state=ObservedTargetState.UNKNOWN,
                reason_code="OBSERVATION_FAILED",
                checked_at=now,
                telemetry_observed_at=None,
                workloads=(),
                endpoints=(),
            )
            self._statuses[spec.application_id] = status
            return status

        # 3. If already READY, return immediately (No-op on healthy target)
        if observation.is_ready:
            status = TargetStatus(
                application_id=spec.application_id,
                cluster=spec.cluster,
                namespace=spec.namespace,
                state=ObservedTargetState.READY,
                reason_code=None,
                checked_at=now,
                telemetry_observed_at=observation.telemetry_observed_at,
                workloads=observation.workloads,
                endpoints=observation.endpoints,
            )
            self._statuses[spec.application_id] = status
            return status

        # 4. Drift detected: trigger reconciliation
        logger.info(f"Target {spec.application_id} is unready, triggering reconciliation.")
        try:
            reconciled = await self.adapter.reconcile(spec, observation)
            state = (
                ObservedTargetState.READY
                if reconciled.is_ready
                else (ObservedTargetState.FAILED if reconciled.error_message else ObservedTargetState.DEGRADED)
            )
            status = TargetStatus(
                application_id=spec.application_id,
                cluster=spec.cluster,
                namespace=spec.namespace,
                state=state,
                reason_code=reconciled.reason_code,
                checked_at=datetime.now(timezone.utc),
                telemetry_observed_at=reconciled.telemetry_observed_at,
                workloads=reconciled.workloads,
                endpoints=reconciled.endpoints,
            )
        except Exception as exc:
            logger.error(f"Reconciliation failed for {spec.application_id}: {exc}")
            status = TargetStatus(
                application_id=spec.application_id,
                cluster=spec.cluster,
                namespace=spec.namespace,
                state=ObservedTargetState.FAILED,
                reason_code="RECONCILE_EXCEPTION",
                checked_at=datetime.now(timezone.utc),
                telemetry_observed_at=None,
                workloads=observation.workloads,
                endpoints=observation.endpoints,
            )

        self._statuses[spec.application_id] = status
        return status
