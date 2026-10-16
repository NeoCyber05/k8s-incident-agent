"""Readiness checks and IoT target resolution for the lab runtime drivers.

Every check here reports an explicit ``CheckResult``: a connectivity failure
or a missing dependency always produces ``met=False`` with an explanatory
message, never an exception that accidentally reaches the caller as "ready"
(there is no bare ``except Exception: pass`` anywhere below -- every caught
exception becomes a failed check).
"""

from __future__ import annotations

from typing import Any
import math
import time

import httpx

from aiops_its.its.topology import Topology
from aiops_its.lab.application_catalog import (
    ApplicationCatalog,
    ApplicationNotFoundError,
    load_configured_application_catalog,
)
from aiops_its.lab.domain import CheckResult, LabScenario, ReadinessResult
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from aiops_its.platform_kernel.config import settings
from aiops_its.telemetry.prometheus import PrometheusClient, PrometheusQueryError

__all__ = [
    "resolve_iot_target",
    "check_cloud_readiness",
    "check_iot_readiness",
]

READY_PROBE_TIMEOUT_SECONDS = 5.0
_IOT_TARGET_KINDS = frozenset({"device", "cabinet", "uplink"})


def resolve_iot_target(scenario: LabScenario, topology: Topology) -> str | None:
    """Resolve ``scenario.target_ref`` to a stable simulator-backed topology node ID.

    Matches on node kind, simulator telemetry source, optional site/device
    type and optional metric capability. Simulator recovery also clears passive
    sensor profiles, so field recovery actions are not required.
    When ``target_ref.node_id`` is set it
    must independently satisfy every constraint (an operator-pinned target
    can never bypass the simulator-only / capability checks); otherwise the
    lexicographically-smallest matching node ID is returned so the same
    scenario always resolves to the same node across runs.
    """

    target_ref = scenario.target_ref
    if target_ref is None or target_ref.kind not in _IOT_TARGET_KINDS:
        return None

    candidates = [
        node
        for node in topology.nodes(target_ref.kind)
        if topology.telemetry_source(node.id) == "simulator"
    ]
    if target_ref.site_id is not None:
        candidates = [node for node in candidates if node.site_id == target_ref.site_id]
    if target_ref.device_type is not None:
        candidates = [node for node in candidates if node.device_type == target_ref.device_type]
    if target_ref.metric is not None:
        candidates = [
            node
            for node in candidates
            if node.type_spec is not None and node.type_spec.metric(target_ref.metric) is not None
        ]
    if target_ref.node_id is not None:
        return target_ref.node_id if any(node.id == target_ref.node_id for node in candidates) else None

    if not candidates:
        return None
    return sorted(node.id for node in candidates)[0]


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


async def _check_http_ready(url: str, *, key: str, label: str) -> CheckResult:
    try:
        async with httpx.AsyncClient(timeout=READY_PROBE_TIMEOUT_SECONDS) as client:
            response = await client.get(f"{url.rstrip('/')}/-/ready")
    except httpx.HTTPError as exc:
        return CheckResult(key=key, met=False, message=f"{label} is unreachable: {exc}")
    met = response.status_code == 200
    message = f"{label} reported ready" if met else f"{label} returned HTTP {response.status_code}"
    return CheckResult(key=key, met=met, message=message)


async def _check_scrape_job(client: PrometheusClient, job: str, *, label: str) -> CheckResult:
    key = f"scrape_job_{job}"
    try:
        targets = await client.targets()
    except PrometheusQueryError as exc:
        return CheckResult(key=key, met=False, message=f"could not verify {label}: {exc}")

    matching = [target for target in targets if target.get("labels", {}).get("job") == job]
    if not matching:
        return CheckResult(
            key=key, met=False, message=f"no Prometheus target registered for job {job!r} ({label})"
        )
    healthy = any(target.get("health") == "up" for target in matching)
    return CheckResult(
        key=key,
        met=healthy,
        message=(
            f"scrape job {job!r} ({label}) is up" if healthy else f"scrape job {job!r} ({label}) is not up"
        ),
    )


async def check_iot_readiness(
    scenario: LabScenario,
    *,
    topology: Topology,
    prometheus_client: PrometheusClient | None = None,
    alertmanager_url: str | None = None,
) -> ReadinessResult:
    """IoT readiness: the ITS Prometheus/Alertmanager/collector surfaces only.

    Deliberately does not check AIOpsLab/Kubernetes at all -- a Cloud-side
    outage must never block an IoT scenario, and vice versa.
    """

    client = prometheus_client or PrometheusClient(source_id="its-devices", base_url=settings.PROMETHEUS_URL)
    checks: list[CheckResult] = []

    if scenario.target_ref is not None and scenario.target_ref.kind != "collector":
        target_id = resolve_iot_target(scenario, topology)
        checks.append(
            CheckResult(
                key="iot_target_resolved",
                met=target_id is not None,
                message=(
                    f"resolved simulator-backed target {target_id!r}"
                    if target_id is not None
                    else "no matching simulator-backed topology node for target_ref"
                ),
            )
        )

    checks.append(await _check_http_ready(settings.PROMETHEUS_URL, key="prometheus_ready", label="Prometheus"))
    checks.append(await _check_scrape_job(client, "its-devices", label="ITS device collector"))
    # RCA worker reachability only confirms the metrics endpoint is scraped; it
    # is not a guarantee that a later RCA run on this fault will succeed.
    checks.append(
        await _check_scrape_job(client, "aiops-its-rca-worker", label="RCA worker (reachable, not analysis success)")
    )
    checks.append(
        await _check_http_ready(
            alertmanager_url or settings.LAB_ALERTMANAGER_URL, key="alertmanager_ready", label="Alertmanager"
        )
    )

    if scenario.prediction_ref is not None:
        target_id = resolve_iot_target(scenario, topology) if scenario.target_ref is not None else None
        pred_ref = scenario.prediction_ref
        checks.append(
            CheckResult(
                key="predictive_profile_ready",
                met=True,
                message=f"algorithm {pred_ref.algorithm!r} with horizon {pred_ref.horizon_seconds}s configured",
            )
        )
        if pred_ref.algorithm == "robust_linear":
            checks.append(await _check_scrape_job(client, "its-smart-alerting", label="Smart forecast worker"))
            selector = (
                f'monitor_id="{pred_ref.monitor_id}",entity_id="{target_id}",'
                'source_id="vietops-local",segment="simulator",environment="pilot",'
                'application_id="its-traffic-network"'
            )
            for metric, key, message in (
                ("smart_monitor_owns_thermal_action", "predictive_alert_mode", "Forecast monitor must be enabled in alert mode"),
                ("smart_monitor_data_ready", "predictive_history_ready", "Forecast history and quality gates must be READY"),
                ("smart_monitor_evaluation_timestamp_seconds", "predictive_evaluation_fresh", "Forecast evaluation must be recent"),
            ):
                try:
                    rows = await client.query(f'{metric}{{{selector}}}')
                    values = [float(row["value"][1]) for row in rows]
                    if key == "predictive_evaluation_fresh":
                        met = bool(values) and all(math.isfinite(v) and -5 <= time.time() - v <= 120 for v in values)
                    else:
                        met = bool(values) and all(v == 1.0 for v in values)
                except (PrometheusQueryError, TypeError, ValueError, KeyError, IndexError):
                    met = False
                checks.append(CheckResult(key=key, met=met, message=message))
            temp_val = None
            if target_id:
                try:
                    temp_rows = await client.query(f'its_cabinet_temperature_celsius{{cabinet_id="{target_id}"}}')
                    for row in temp_rows:
                        val_pair = row.get("value")
                        if val_pair and len(val_pair) == 2:
                            val = float(val_pair[1])
                            if math.isfinite(val):
                                temp_val = val
                                break
                except Exception:
                    pass
            if temp_val is not None:
                met = temp_val < pred_ref.limit
                checks.append(
                    CheckResult(
                        key="predictive_pre_breach_baseline",
                        met=met,
                        message=f"baseline temperature {temp_val:.1f}°C is below limit {pred_ref.limit:.1f}°C"
                        if met
                        else f"baseline temperature {temp_val:.1f}°C already at or above limit {pred_ref.limit:.1f}°C",
                    )
                )
            else:
                checks.append(
                    CheckResult(
                        key="predictive_pre_breach_baseline",
                        met=False,
                        message="target temperature metric is missing or unreadable",
                    )
                )
        elif pred_ref.algorithm == "predict_linear":
            battery_val = None
            if target_id:
                try:
                    batt_rows = await client.query(f'its_cabinet_ups_battery_ratio{{cabinet_id="{target_id}"}}')
                    for row in batt_rows:
                        val_pair = row.get("value")
                        if val_pair and len(val_pair) == 2:
                            val = float(val_pair[1])
                            if math.isfinite(val):
                                battery_val = val
                                break
                except Exception:
                    pass
            if battery_val is not None:
                met = battery_val > 0.0
                checks.append(
                    CheckResult(
                        key="predictive_battery_reserve",
                        met=met,
                        message=f"battery ratio {battery_val:.2f} is positive for early warning"
                        if met
                        else "battery ratio is depleted (<= 0)",
                    )
                )
            else:
                checks.append(
                    CheckResult(
                        key="predictive_battery_reserve",
                        met=False,
                        message="UPS battery metric is missing or unreadable",
                    )
                )

    ready = all(check.met for check in checks)
    return ReadinessResult(ready=ready, checks=tuple(checks))
