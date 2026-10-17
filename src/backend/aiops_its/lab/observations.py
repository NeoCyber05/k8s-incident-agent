"""Operational-sample collection shared by the Cloud and IoT drivers.

Every sample here comes from an external surface a real monitor would read
(Prometheus, the AIOpsLab fleet status, Mongo telemetry history) -- never
from the simulator's or fault-injector's own ``/state`` truth. Leaking that
ground truth into an "observed" sample would make the demo's recovery
verification trivially pass regardless of what actually happened.

Missing data stays absent (``value=None``); nothing here zero-fills a metric
that could not be read, and a stale measurement never counts as fresh just
because Prometheus was *asked* about it again a moment ago -- freshness is
judged against the data source's own last-measurement timestamp, never the
query's evaluation time.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Iterable

from aiops_its.its.topology import Topology
from aiops_its.lab.application_catalog import ApplicationCatalog, load_configured_application_catalog
from aiops_its.lab.domain import ObservationSnapshot, ObservedSample
from aiops_its.lab.models import LabRun
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from aiops_its.platform_kernel.config import settings
from aiops_its.telemetry.prometheus import PrometheusClient, PrometheusClientFactory, PrometheusQueryError

__all__ = [
    "sample_is_fresh",
    "build_snapshot",
    "observe_cloud_run",
    "observe_iot_run",
    "observe_run",
]

# A measurement timestamp further than this into the future than "now" is
# treated as untrustworthy clock skew, never as "fresh".
MAX_FUTURE_SKEW_SECONDS = 5.0

CLOUD_SAMPLE_MAX_AGE_SECONDS = 60.0
IOT_COLLECTOR_POLL_MAX_AGE_SECONDS = 60.0

# Per-source collector measurement timestamp (its/collector/exporter.py). This
# is a real "the collector last touched the device fleet at this time" value,
# unlike a Prometheus instant-query's own evaluation timestamp.
POLL_TIMESTAMP_METRIC = "its_collector_last_poll_timestamp_seconds"


def sample_is_fresh(observed_at_epoch: float | None, *, now: datetime, max_age_seconds: float) -> bool:
    """True only when ``observed_at_epoch`` is a real, recent measurement.

    Rejects null/non-finite timestamps, timestamps more than
    ``MAX_FUTURE_SKEW_SECONDS`` in the future (clock skew/bad data), and ages
    beyond ``max_age_seconds``. Re-querying the same stale measurement a
    moment later does not change its age -- freshness always tracks the
    measurement's own timestamp, never when it was last asked about.
    """

    if observed_at_epoch is None or not math.isfinite(observed_at_epoch):
        return False
    age_seconds = now.timestamp() - observed_at_epoch
    if age_seconds < -MAX_FUTURE_SKEW_SECONDS:
        return False
    return age_seconds <= max_age_seconds


def _parse_instant_value(rows: list[dict[str, Any]]) -> float | None:
    """Scalar value from a Prometheus ``/api/v1/query`` result; ``None`` if absent/invalid."""

    for row in rows:
        value_pair = row.get("value")
        if not value_pair or len(value_pair) != 2:
            continue
        try:
            value = float(value_pair[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            return value
    return None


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


def build_snapshot(
    samples: Iterable[ObservedSample], *, captured_at: datetime | None = None
) -> ObservationSnapshot:
    """Assemble a snapshot; ``complete``/``normal`` are derived, never asserted by the caller.

    ``complete`` requires every sample to have an actual value (nothing
    zero-filled in its place). ``normal`` additionally requires every sample
    to be explicitly flagged normal -- an unknown (``None``) or false flag on
    any single sample is enough to make the whole snapshot not-normal.
    """

    materialized = tuple(samples)
    captured_at = captured_at or datetime.now(timezone.utc)
    complete = bool(materialized) and all(sample.value is not None for sample in materialized)
    normal = complete and all(sample.normal is True for sample in materialized)
    return ObservationSnapshot(captured_at=captured_at, samples=materialized, complete=complete, normal=normal)


async def observe_cloud_run(
    run: LabRun,
    *,
    runtime_client: AIOpsLabRuntimeClient | None = None,
    application_catalog: ApplicationCatalog | None = None,
    client_factory: PrometheusClientFactory | None = None,
    now: datetime | None = None,
) -> ObservationSnapshot:
    """Cloud operational samples: the application's canonical signals plus fleet health.

    Freshness and "request succeeded" both come from the AIOpsLab fleet's own
    reported ``telemetry_observed_at``/workload status -- never from the
    Prometheus query's own evaluation timestamp, and never from the runtime's
    internal fault-injection state.
    """

    now = now or datetime.now(timezone.utc)
    if run.application_id is None:
        return build_snapshot((), captured_at=now)

    catalog = application_catalog or load_configured_application_catalog()
    factory = client_factory or PrometheusClientFactory(catalog.telemetry_sources)
    client_runtime = runtime_client or AIOpsLabRuntimeClient(settings.AIOPSLAB_RUNTIME_URL)
    application = catalog.get(run.application_id)
    prometheus_client = factory.client(application.telemetry_source)

    status_payload: dict[str, Any] | None = None
    try:
        status_payload = await client_runtime.get_target_status(application.application_id)
    except AIOpsLabRuntimeError:
        status_payload = None

    telemetry_observed_at = _parse_iso(status_payload.get("telemetry_observed_at")) if status_payload else None
    telemetry_epoch = telemetry_observed_at.timestamp() if telemetry_observed_at else None
    fresh = sample_is_fresh(telemetry_epoch, now=now, max_age_seconds=CLOUD_SAMPLE_MAX_AGE_SECONDS)

    signal_map = {
        "traffic": application.signals.traffic,
        "errors": application.signals.errors,
        "latency_p95": application.signals.latency_p95,
        "saturation": application.signals.saturation,
    }

    samples: list[ObservedSample] = []
    for key, metric_name in signal_map.items():
        request_succeeded = True
        value: float | None = None
        try:
            rows = await prometheus_client.query(metric_name)
            value = _parse_instant_value(rows)
        except PrometheusQueryError:
            request_succeeded = False
        samples.append(
            ObservedSample(
                key=key,
                value=value,
                observed_at=telemetry_observed_at,
                source=f"prometheus:{application.telemetry_source}",
                normal=bool(request_succeeded and value is not None and fresh),
            )
        )

    if status_payload is not None:
        workloads = status_payload.get("workloads") or []
        total = len(workloads)
        ready_count = sum(1 for workload in workloads if workload.get("ready"))
        ratio = (ready_count / total) if total else None
        samples.append(
            ObservedSample(
                key="workloads_ready_ratio",
                value=ratio,
                observed_at=telemetry_observed_at,
                source="aiopslab_runtime",
                normal=bool(ratio is not None and ratio == 1.0 and fresh),
            )
        )
    else:
        samples.append(
            ObservedSample(
                key="workloads_ready_ratio",
                value=None,
                observed_at=None,
                source="aiopslab_runtime",
                normal=False,
            )
        )

    return build_snapshot(samples, captured_at=now)


async def observe_iot_run(
    run: LabRun,
    *,
    prometheus_client: PrometheusClient | None = None,
    now: datetime | None = None,
    topology: Topology | None = None,
) -> ObservationSnapshot:
    """IoT operational samples: collector poll freshness plus the targeted device's health.

    Both samples share the collector's own last-poll timestamp as their
    freshness source -- a device's catalog metric only changes when the
    collector actually polls it, so an instant query's own evaluation time
    would never reveal a stalled collector.
    """

    now = now or datetime.now(timezone.utc)
    client = prometheus_client or PrometheusClient(source_id="its-devices", base_url=settings.PROMETHEUS_URL)

    poll_value: float | None = None
    poll_request_succeeded = True
    try:
        poll_rows = await client.query(f'{POLL_TIMESTAMP_METRIC}{{job="its-devices"}}')
        poll_value = _parse_instant_value(poll_rows)
    except PrometheusQueryError:
        poll_request_succeeded = False

    collector_fresh = sample_is_fresh(poll_value, now=now, max_age_seconds=IOT_COLLECTOR_POLL_MAX_AGE_SECONDS)
    poll_observed_at = datetime.fromtimestamp(poll_value, tz=timezone.utc) if poll_value is not None else None

    samples: list[ObservedSample] = [
        ObservedSample(
            key="collector_last_poll_timestamp_seconds",
            value=poll_value,
            observed_at=poll_observed_at,
            source="prometheus:its-devices",
            normal=bool(poll_request_succeeded and poll_value is not None and collector_fresh),
        )
    ]

    if run.target_id:
        metric, label, key = {
            "cabinet": ("its_cabinet_power_supply_ok", "cabinet_id", "cabinet_power_supply_ok"),
            "uplink": ("its_uplink_up", "uplink_id", "uplink_up"),
        }.get(run.target_kind, ("its_device_up", "device_id", "device_up"))
        device_request_succeeded = True
        device_value: float | None = None
        try:
            up_rows = await client.query(f'{metric}{{{label}="{run.target_id}"}}')
            device_value = _parse_instant_value(up_rows)
        except PrometheusQueryError:
            device_request_succeeded = False

        # The device's own catalog value shares the collector's poll
        # freshness: a Prometheus instant query always reports "now" as its
        # evaluation time regardless of how old the underlying measurement
        # really is, so the collector's own timestamp is the only honest
        # freshness signal available here.
        samples.append(
            ObservedSample(
                key=key,
                value=device_value,
                observed_at=poll_observed_at,
                source="prometheus:its-devices",
                normal=bool(
                    device_request_succeeded
                    and device_value == 1.0
                    and collector_fresh
                ),
            )
        )

        # Recovery must clear the measured fault as well as restore connectivity.
        if topology is not None:
            checks: list[tuple[str, str, str, float]] = []
            if run.target_kind == "cabinet":
                checks.append((
                    "cabinet_temperature_celsius",
                    f'its_cabinet_temperature_celsius{{cabinet_id="{run.target_id}"}}',
                    "above", 55.0,
                ))
            elif run.target_kind == "device":
                node = topology.node(run.target_id)
                for spec in node.type_spec.metrics if node.type_spec is not None else ():
                    limit = spec.warning if spec.warning is not None else spec.critical
                    if limit is not None:
                        checks.append((
                            spec.key,
                            f'its_device_metric{{device_id="{run.target_id}",metric="{spec.key}"}}',
                            spec.direction, limit,
                        ))
            for key, expression, direction, limit in checks:
                try:
                    value = _parse_instant_value(await client.query(expression))
                except PrometheusQueryError:
                    value = None
                normal = value is not None and (value <= limit if direction == "above" else value >= limit)
                samples.append(ObservedSample(
                    key=key, value=value, observed_at=poll_observed_at,
                    source="prometheus:its-devices", normal=normal and collector_fresh,
                ))

    return build_snapshot(samples, captured_at=now)


async def observe_run(
    run: LabRun,
    *,
    runtime_client: AIOpsLabRuntimeClient | None = None,
    application_catalog: ApplicationCatalog | None = None,
    client_factory: PrometheusClientFactory | None = None,
    prometheus_client: PrometheusClient | None = None,
    now: datetime | None = None,
) -> ObservationSnapshot:
    """Dispatch to the domain-appropriate observation collector for ``run``."""

    if run.domain == "iot":
        return await observe_iot_run(run, prometheus_client=prometheus_client, now=now)
    return await observe_cloud_run(
        run,
        runtime_client=runtime_client,
        application_catalog=application_catalog,
        client_factory=client_factory,
        now=now,
    )
