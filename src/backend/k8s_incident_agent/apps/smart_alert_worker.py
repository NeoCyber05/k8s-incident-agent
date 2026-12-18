"""Process entrypoint for the ITS smart alerting worker (Task 8).

Wires the real collaborators (Prometheus reader, pure detection service,
Postgres-backed repository, Prometheus exporter) into
``k8s_incident_agent.detection.smart.worker.SmartAlertWorker`` and runs its tick loop
forever, exposing the committed-decision exporter on
``SMART_ALERT_METRICS_PORT`` (default 9107). There is no query endpoint
here -- the HTTP server only ever serves the pre-committed decisions the
worker already durably wrote via ``SmartMonitorRepository``.
"""

from __future__ import annotations

import asyncio

import prometheus_client

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.detection.smart.exporter import SmartDecisionCollector, build_registry
from k8s_incident_agent.detection.smart.prometheus import SmartSeriesReader
from k8s_incident_agent.detection.smart.repository import SmartMonitorRepository
from k8s_incident_agent.detection.smart.service import SmartDetectionService
from k8s_incident_agent.detection.smart.worker import SmartAlertWorker
from k8s_incident_agent.lab.application_catalog import TelemetrySourceCatalog, default_telemetry_sources_path
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import close_mongo_client, get_mongo_database
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.telemetry.prometheus import PrometheusClientFactory

logger = get_logger("k8s_incident_agent.smart_alert_worker")


def start_metrics_server(port: int, exporter: SmartDecisionCollector) -> None:
    try:
        prometheus_client.start_http_server(port, registry=build_registry(exporter))
        logger.info(f"Smart alerting decision exporter started on port {port}")
    except Exception as exc:
        logger.warning(f"Failed to start smart alerting metrics server on port {port}: {exc}")


async def main(db: AsyncDatabase | None = None) -> None:
    exporter = SmartDecisionCollector()
    start_metrics_server(settings.SMART_ALERT_METRICS_PORT, exporter)

    catalog = TelemetrySourceCatalog.from_file(default_telemetry_sources_path())
    reader = SmartSeriesReader(PrometheusClientFactory(catalog))
    detector = SmartDetectionService()

    mongo_db = db if db is not None else get_mongo_database()
    repository = SmartMonitorRepository(mongo_db)
    worker = SmartAlertWorker.from_config(
        settings.SMART_ALERT_MONITORS_PATH,
        reader=reader,
        detector=detector,
        repository=repository,
        exporter=exporter,
        lease_seconds=settings.SMART_ALERT_LEASE_SECONDS,
        diagnostic_snapshot_seconds=settings.SMART_ALERT_DIAGNOSTIC_SNAPSHOT_SECONDS,
    )
    if worker.monitor_load_failures:
        logger.warning(
            f"smart alert worker: {len(worker.monitor_load_failures)} monitor config entrie(s) "
            f"failed to load: {[f.identifier for f in worker.monitor_load_failures]}"
        )
    try:
        await worker.run_forever(settings.SMART_ALERT_TICK_INTERVAL_SECONDS)
    finally:
        if db is None:
            await close_mongo_client()


if __name__ == "__main__":
    asyncio.run(main())
