"""Telemetry and observability integration for SRE dashboards."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import httpx

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.bff.telemetry")


def resolve_prometheus_urls() -> List[str]:
    urls = []
    if settings.PROMETHEUS_URL:
        urls.append(settings.PROMETHEUS_URL.rstrip("/"))
    urls.extend(["http://prometheus:9090", "http://localhost:9090", "http://127.0.0.1:9090"])
    return list(dict.fromkeys(urls))


def resolve_loki_urls() -> List[str]:
    urls = []
    if settings.LOKI_URL:
        urls.append(settings.LOKI_URL.rstrip("/"))
    urls.extend(["http://loki:3100", "http://localhost:3100", "http://127.0.0.1:3100"])
    return list(dict.fromkeys(urls))


def resolve_sample_service_urls() -> List[str]:
    urls = []
    if settings.SAMPLE_SERVICE_URL:
        urls.append(settings.SAMPLE_SERVICE_URL.rstrip("/"))
    urls.extend(["http://sample-service:8000", "http://localhost:8001", "http://127.0.0.1:8001"])
    return list(dict.fromkeys(urls))


def application_cpu_query(namespace: str, *, by_pod: bool = False) -> str:
    grouping = " by (pod)" if by_pod else ""
    return (
        f'sum{grouping}(rate(container_cpu_usage_seconds_total'
        f'{{namespace="{namespace}",container!="",image!=""}}[1m]))'
    )


def _configured_prometheus_factory():
    from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
    from k8s_incident_agent.telemetry.prometheus import PrometheusClientFactory

    catalogue = load_configured_application_catalog()
    return PrometheusClientFactory(catalogue.telemetry_sources)


async def query_prometheus_instant(
    query: str,
    source_id: str | None = None,
    client_factory: Any | None = None,
) -> Optional[List[Dict[str, Any]]]:
    """Execute an instant PromQL query against the first reachable Prometheus instance."""
    if source_id is not None:
        factory = client_factory or _configured_prometheus_factory()
        return await factory.client(source_id).query(query)
    urls = resolve_prometheus_urls()
    async with httpx.AsyncClient(timeout=3.0) as client:
        for base in urls:
            try:
                resp = await client.get(f"{base}/api/v1/query", params={"query": query})
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("data", {}).get("result", [])
            except Exception:
                continue
    return None


async def query_prometheus_range(
    query: str,
    start: float,
    end: float,
    step: str = "15s",
    source_id: str | None = None,
    client_factory: Any | None = None,
) -> Optional[List[Dict[str, Any]]]:
    """Execute a range PromQL query against the first reachable Prometheus instance."""
    if source_id is not None:
        if client_factory is None:
            client_factory = _configured_prometheus_factory()
        results = await client_factory.client(source_id).query_range(query, start, end, step)
        return sanitize_prometheus_matrix(results)

    urls = resolve_prometheus_urls()
    async with httpx.AsyncClient(timeout=5.0) as client:
        for base in urls:
            try:
                resp = await client.get(
                    f"{base}/api/v1/query_range",
                    params={
                        "query": query,
                        "start": str(int(start)),
                        "end": str(int(end)),
                        "step": step,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return sanitize_prometheus_matrix(data.get("data", {}).get("result", []))
            except Exception as ex:
                logger.debug(f"Failed query_range on {base}: {ex}")
                continue
    return None


async def fetch_prometheus_targets(
    source_id: str | None = None,
    client_factory: Any | None = None,
) -> List[Dict[str, Any]]:
    """Retrieve active and healthy scrape targets from Prometheus."""
    if source_id is not None:
        factory = client_factory or _configured_prometheus_factory()
        active = await factory.client(source_id).targets()
        return [
            {
                "instance": target.get("labels", {}).get("instance", "unknown"),
                "job": target.get("labels", {}).get("job", "unknown"),
                "namespace": target.get("discoveredLabels", {}).get("__meta_kubernetes_namespace"),
                "pod": target.get("discoveredLabels", {}).get("__meta_kubernetes_pod_name"),
                "health": target.get("health", "unknown"),
                "scrape_url": target.get("scrapeUrl", ""),
                "last_scrape": target.get("lastScrape", ""),
                "last_duration_ms": round(float(target.get("lastScrapeDuration", 0)) * 1000, 2),
            }
            for target in active
        ]
    urls = resolve_prometheus_urls()
    async with httpx.AsyncClient(timeout=3.0) as client:
        for base in urls:
            try:
                resp = await client.get(f"{base}/api/v1/targets")
                if resp.status_code == 200:
                    data = resp.json()
                    active = data.get("data", {}).get("activeTargets", [])
                    return [
                        {
                            "instance": t.get("labels", {}).get("instance", "unknown"),
                            "job": t.get("labels", {}).get("job", "unknown"),
                            "namespace": t.get("discoveredLabels", {}).get("__meta_kubernetes_namespace"),
                            "pod": t.get("discoveredLabels", {}).get("__meta_kubernetes_pod_name"),
                            "health": t.get("health", "unknown"),
                            "scrape_url": t.get("scrapeUrl", ""),
                            "last_scrape": t.get("lastScrape", ""),
                            "last_duration_ms": round(float(t.get("lastScrapeDuration", 0)) * 1000, 2),
                        }
                        for t in active
                    ]
            except Exception:
                continue
    return []


async def fetch_loki_services() -> List[str]:
    """Fetch active service names currently ingesting logs to Loki."""
    urls = resolve_loki_urls()
    async with httpx.AsyncClient(timeout=3.0) as client:
        for base in urls:
            try:
                resp = await client.get(f"{base}/loki/api/v1/label/service/values")
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("data", [])
            except Exception:
                continue
    return []


async def query_loki_logs_range(
    query: str,
    start_ns: Optional[int] = None,
    end_ns: Optional[int] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Fetch structured log entries matching LogQL from Loki."""
    urls = resolve_loki_urls()
    params: Dict[str, Any] = {"query": query, "limit": limit}
    if start_ns:
        params["start"] = str(start_ns)
    if end_ns:
        params["end"] = str(end_ns)

    async with httpx.AsyncClient(timeout=5.0) as client:
        for base in urls:
            try:
                resp = await client.get(f"{base}/loki/api/v1/query_range", params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    streams = data.get("data", {}).get("result", [])
                    entries: List[Dict[str, Any]] = []
                    for s in streams:
                        stream_labels = s.get("stream", {})
                        for ts, line in s.get("values", []):
                            entries.append({
                                "timestamp": ts,
                                "line": line,
                                "stream": stream_labels,
                            })
                    return entries
            except Exception:
                continue
    return []


async def check_service_health(name: str, check_fn) -> Dict[str, Any]:
    try:
        ok, detail = await check_fn()
        return {"name": name, "status": "UP" if ok else "DOWN", "detail": detail}
    except Exception as ex:
        return {"name": name, "status": "DOWN", "detail": str(ex)}


import math

def safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (ValueError, TypeError):
        return default


def optional_float(val: Any) -> float | None:
    try:
        result = float(val)
    except (ValueError, TypeError):
        return None
    return result if math.isfinite(result) else None


def sanitize_prometheus_matrix(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    clean = []
    for item in results:
        vals = item.get("values", [])
        clean_vals = []
        for point in vals:
            if len(point) == 2:
                ts, val = point
                try:
                    f = float(val)
                    if math.isnan(f) or math.isinf(f):
                        clean_vals.append([ts, "0"])
                    else:
                        clean_vals.append([ts, str(f)])
                except (ValueError, TypeError):
                    clean_vals.append([ts, "0"])
            else:
                clean_vals.append(point)
        clean.append({
            "metric": item.get("metric", {}),
            "values": clean_vals,
        })
    return clean


async def get_system_telemetry_snapshot(
    source_id: str | None = None,
    application_id: str | None = None,
) -> Dict[str, Any]:
    """Consolidated telemetry snapshot for SRE Expert Dashboard."""
    application = None
    if application_id is not None:
        catalogue = __import__(
            "k8s_incident_agent.lab.application_catalog", fromlist=["load_configured_application_catalog"]
        ).load_configured_application_catalog()
        application = catalogue.get(application_id)
        source_id = source_id or application.telemetry_source
        selector = f'{{application="{application.application_id}"}}'
        signal_queries = [
            f"sum({application.signals.traffic}{selector})",
            f"avg({application.signals.errors}{selector})",
            f"avg({application.signals.latency_p95}{selector} == {application.signals.latency_p95}{selector})",
            application_cpu_query(application.namespace),
        ]
    else:
        signal_queries = [
            "sum(rate(http_requests_total[1m]))",
            'sum(rate(http_requests_total{status=~"5.."}[1m]))',
            'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[1m])))',
            'sum(process_resident_memory_bytes) / 1024 / 1024',
        ]
    # Run queries concurrently
    tasks = [
        fetch_prometheus_targets(source_id=source_id),
        fetch_loki_services(),
        *(query_prometheus_instant(query, source_id=source_id) for query in signal_queries),
    ]
    if application is not None:
        tasks.append(query_prometheus_instant(
            application_cpu_query(application.namespace, by_pod=True), source_id=source_id
        ))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    targets = results[0] if isinstance(results[0], list) else []
    loki_services = results[1] if isinstance(results[1], list) else []

    rps_data = results[2] if isinstance(results[2], list) and results[2] else []
    err_data = results[3] if isinstance(results[3], list) and results[3] else []
    lat_data = results[4] if isinstance(results[4], list) and results[4] else []
    mem_data = results[5] if isinstance(results[5], list) and results[5] else []
    cpu_data = results[6] if application is not None and isinstance(results[6], list) else []
    cpu_by_service: dict[str, float] = {}
    for sample in cpu_data:
        pod = sample.get("metric", {}).get("pod", "")
        service_name = re.sub(r"-[a-z0-9]{8,10}-[a-z0-9]{5}$", "", pod)
        if "value" in sample:
            cpu_by_service[service_name] = cpu_by_service.get(service_name, 0.0) + safe_float(sample["value"][1])

    total_rps = optional_float(rps_data[0]["value"][1]) if rps_data and "value" in rps_data[0] else None
    error_value = optional_float(err_data[0]["value"][1]) if err_data and "value" in err_data[0] else None
    error_percent = (
        round(error_value * 100, 2) if application_id and error_value is not None
        else round(error_value / total_rps * 100, 2) if error_value is not None and total_rps
        else None
    )
    latency_value = optional_float(lat_data[0]["value"][1]) if lat_data and "value" in lat_data[0] else None
    p95_latency_ms = round(latency_value * 1000, 2) if latency_value is not None else None
    saturation_value = optional_float(mem_data[0]["value"][1]) if mem_data and "value" in mem_data[0] else None
    memory_mb = round(saturation_value, 1) if saturation_value is not None and application is None else None
    cpu_cores_total = round(saturation_value, 4) if saturation_value is not None and application is not None else None

    # Service matrix
    up_targets = sum(1 for t in targets if t.get("health") == "up")
    total_targets = len(targets)
    target_by_service: dict[str, dict[str, Any]] = {}
    if application is not None:
        for target in targets:
            if target.get("job") != "istio-mesh" or target.get("namespace") != application.namespace:
                continue
            pod = target.get("pod") or ""
            service_name = re.sub(r"-[a-z0-9]{8,10}-[a-z0-9]{5}$", "", pod)
            target_by_service[service_name] = target

    # Monitored service catalog summary
    services_matrix = [
        {
            "name": "sample-service",
            "type": "Target Microservice",
            "port": 8001,
            "status": "UP" if any(t["job"] == "sample-service" and t["health"] == "up" for t in targets) else "DOWN",
            "scrape_job": "sample-service",
            "endpoint": "http://localhost:8001",
        },
        {
            "name": "k8s-incident-agent-api",
            "type": "Core Ingestion & BFF",
            "port": 8000,
            "status": "UP" if any(t["job"] == "k8s-incident-agent-api" and t["health"] == "up" for t in targets) else "DOWN",
            "scrape_job": "k8s-incident-agent-api",
            "endpoint": "http://localhost:8000",
        },
        {
            "name": "prometheus",
            "type": "Time-Series Telemetry Engine",
            "port": 9090,
            "status": "UP" if targets else "DOWN",
            "scrape_job": "prometheus",
            "endpoint": "http://localhost:9090",
        },
        {
            "name": "loki",
            "type": "Log Aggregation Engine",
            "port": 3100,
            "status": "UP" if loki_services or resolve_loki_urls() else "DOWN",
            "endpoint": "http://localhost:3100",
            "streams_count": len(loki_services),
        },
        {
            "name": "alertmanager",
            "type": "Alert Dispatcher & Deduplication",
            "port": 9093,
            "status": "UP",
            "endpoint": "http://localhost:9093",
        },
        {
            "name": "postgres",
            "type": "Incident Relational Store",
            "port": 5432,
            "status": "UP",
            "endpoint": "postgresql://localhost:5432",
        },
    ] if application is None else [
        {
            "name": service.service_id,
            "type": "Application service",
            "namespace": application.namespace,
            "port": application.frontend.port if service.service_id == application.frontend.service else None,
            "status": "UP" if target_by_service.get(service.service_id, {}).get("health") == "up" else "DOWN" if target_by_service.get(service.service_id, {}).get("health") == "down" else "UNKNOWN",
            "scrape_job": None,
            "endpoint": "",
            "cpu_cores": round(cpu_by_service[service.service_id], 4)
            if service.service_id in cpu_by_service else None,
        }
        for service in application.services
    ]

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "telemetry_source": source_id or "vietops-local",
        "application_id": application_id,
        "golden_signals": {
            "request_rate_rps": round(total_rps, 3) if total_rps is not None else None,
            "error_rate_percent": error_percent,
            "p95_latency_ms": p95_latency_ms,
            "resident_memory_mb": memory_mb,
            "cpu_cores_total": cpu_cores_total,
        },
        "targets": {
            "up_count": up_targets,
            "total_count": total_targets,
            "items": targets,
        },
        "loki": {
            "status": "UP" if loki_services else "READY",
            "active_services": loki_services,
            "stream_count": len(loki_services),
        },
        "services": services_matrix,
    }
