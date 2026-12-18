"""Readiness checks for the lab runtime drivers."""

from __future__ import annotations

from k8s_incident_agent.lab.application_catalog import (
    ApplicationCatalog,
    ApplicationNotFoundError,
    load_configured_application_catalog,
)
from k8s_incident_agent.lab.domain import CheckResult, LabScenario, ReadinessResult
from k8s_incident_agent.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from k8s_incident_agent.platform_kernel.config import settings

__all__ = [
    "check_cloud_readiness",
]

READY_PROBE_TIMEOUT_SECONDS = 5.0


async def check_cloud_readiness(
    scenario: LabScenario,
    *,
    runtime_client: AIOpsLabRuntimeClient | None = None,
    application_catalog: ApplicationCatalog | None = None,
) -> ReadinessResult:
    """Cloud readiness: AIOpsLab runtime + Kubernetes preflight, and the target's own state.

    Fails whenever the target is reported ``DEGRADED``/anything but
    ``READY``, or when its status could not be read at all -- an unreadable
    target status is a failed check, never treated as implicitly ready.
    """

    client = runtime_client or AIOpsLabRuntimeClient(settings.AIOPSLAB_RUNTIME_URL)
    checks: list[CheckResult] = []

    try:
        payload = await client.readiness()
    except AIOpsLabRuntimeError as exc:
        checks.append(
            CheckResult(
                key="aiopslab_runtime_reachable",
                met=False,
                message=f"AIOpsLab runtime readiness check failed: {exc}",
            )
        )
        return ReadinessResult(ready=False, checks=tuple(checks))

    runtime_ready = bool(payload.get("runtime"))
    kubernetes_ready = bool(payload.get("kubernetes"))
    checks.append(
        CheckResult(
            key="aiopslab_runtime_reachable",
            met=runtime_ready,
            message="AIOpsLab runtime reachable" if runtime_ready else "AIOpsLab runtime did not report ready",
        )
    )
    checks.append(
        CheckResult(
            key="kubernetes_reachable",
            met=kubernetes_ready,
            message="Kubernetes cluster reachable" if kubernetes_ready else "Kubernetes cluster is not reachable",
        )
    )

    if scenario.application_id is not None:
        catalog = application_catalog or load_configured_application_catalog()
        try:
            application = catalog.get(scenario.application_id)
        except ApplicationNotFoundError as exc:
            checks.append(CheckResult(key="target_state", met=False, message=str(exc)))
        else:
            try:
                status = await client.get_target_status(application.application_id)
            except AIOpsLabRuntimeError as exc:
                checks.append(
                    CheckResult(
                        key="target_state",
                        met=False,
                        message=f"target status could not be read: {exc}",
                    )
                )
            else:
                state = str(status.get("state") or "UNKNOWN")
                met = state == "READY"
                checks.append(
                    CheckResult(
                        key="target_state",
                        met=met,
                        message=f"target state is {state}" if met else f"target is not ready (state={state})",
                    )
                )

    ready = all(check.met for check in checks)
    return ReadinessResult(ready=ready, checks=tuple(checks))
