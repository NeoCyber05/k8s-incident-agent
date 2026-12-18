"""Demo and real-service control endpoints.

Provides interactive endpoints to control sample-service failure modes,
generate workload traffic, and inspect live Prometheus scraping.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal
import httpx
from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.platform_kernel.tracing import traced_get

logger = get_logger("k8s_incident_agent.apps.demo_api")
demo_router = APIRouter(prefix="/api/v1/demo", tags=["demo"])


class FailureModePayload(BaseModel):
    mode: Literal["normal", "high_error", "high_latency"] = Field(
        ..., description="Failure mode to configure on the sample service"
    )
    enabled: bool = True


class WorkloadPayload(BaseModel):
    requests: int = Field(default=10, ge=1, le=100, description="Number of HTTP requests to generate")
    concurrency: int = Field(default=2, ge=1, le=10, description="Concurrent workers")


def _resolve_sample_service_urls() -> list[str]:
    """Provide primary and fallback URLs for sample-service (Docker vs localhost)."""
    urls = []
    if settings.SAMPLE_SERVICE_URL:
        urls.append(settings.SAMPLE_SERVICE_URL.rstrip("/"))
    urls.extend(["http://localhost:8001", "http://127.0.0.1:8001", "http://sample-service:8000"])
    # Deduplicate preserving order
    return list(dict.fromkeys(urls))


def _resolve_prometheus_urls() -> list[str]:
    urls = []
    if settings.PROMETHEUS_URL:
        urls.append(settings.PROMETHEUS_URL.rstrip("/"))
    urls.extend(["http://localhost:9090", "http://127.0.0.1:9090", "http://prometheus:9090"])
    return list(dict.fromkeys(urls))


async def _fetch_first_available(urls: list[str], path: str, method: str = "GET", **kwargs: Any) -> tuple[str, httpx.Response]:
    last_error: Exception | None = None
    async with httpx.AsyncClient(timeout=3.0) as client:
        for base_url in urls:
            try:
                url = f"{base_url}{path}"
                if method == "POST":
                    resp = await client.post(url, **kwargs)
                else:
                    resp = await client.get(url, **kwargs)
                return base_url, resp
            except (httpx.RequestError, httpx.HTTPStatusError) as exc:
                last_error = exc
                continue
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"None of the target URLs could be reached for path {path}: {last_error}",
    )


@demo_router.get("/service/status")
async def get_service_status():
    """Inspect connectivity and current status of sample-service and Prometheus."""
    sample_urls = _resolve_sample_service_urls()
    prom_urls = _resolve_prometheus_urls()

    sample_status = {"connected": False, "url": None, "health": None, "mode": "unknown"}
    prom_status = {"connected": False, "url": None}

    # Check sample-service
    for base_url in sample_urls:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                res = await client.get(f"{base_url}/health")
                if res.status_code == 200:
                    sample_status = {
                        "connected": True,
                        "url": base_url,
                        "health": res.json(),
                        "mode": "normal",
                    }
                    break
        except Exception:
            continue

    # Check Prometheus
    for base_url in prom_urls:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                res = await client.get(f"{base_url}/-/healthy")
                if res.status_code == 200:
                    prom_status = {"connected": True, "url": base_url}
                    break
        except Exception:
            continue

    return {
        "service": "sample-service",
        "sample_service": sample_status,
        "prometheus": prom_status,
    }


@demo_router.post("/service/failure-mode")
async def set_service_failure_mode(payload: FailureModePayload):
    """Switch failure mode on sample-service (normal, high_error, high_latency)."""
    sample_urls = _resolve_sample_service_urls()
    base_url, resp = await _fetch_first_available(
        sample_urls,
        "/demo/failure-mode",
        method="POST",
        json={"mode": payload.mode, "enabled": payload.enabled},
    )
    return {
        "status": "success",
        "sample_service_url": base_url,
        "response": resp.json() if resp.status_code == 200 else resp.text,
    }


@demo_router.post("/service/workload")
async def generate_service_workload(request: Request, payload: WorkloadPayload):
    """Generate continuous HTTP traffic to sample-service/work to produce real Prometheus metrics."""
    sample_urls = _resolve_sample_service_urls()
    target_base = None

    for base in sample_urls:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                res = await client.get(f"{base}/health")
                if res.status_code == 200:
                    target_base = base
                    break
        except Exception:
            continue

    if not target_base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sample service is not reachable to generate workload.",
        )

    sem = asyncio.Semaphore(payload.concurrency)
    results: list[int] = []

    async def _send_request():
        async with sem:
            async with httpx.AsyncClient(timeout=5.0) as client:
                try:
                    res = await traced_get(client, f"{target_base}/work",
                                           tracer=request.app.state.cloud_tracing.tracer,
                                           service_name="sample-service")
                    results.append(res.status_code)
                except httpx.RequestError as exc:
                    logger.warning(f"Workload request failed: {exc}")
                    results.append(0)

    tasks = [_send_request() for _ in range(payload.requests)]
    await asyncio.gather(*tasks)

    status_counts: dict[str, int] = {}
    for code in results:
        key = str(code) if code > 0 else "error"
        status_counts[key] = status_counts.get(key, 0) + 1

    return {
        "status": "completed",
        "sample_service_url": target_base,
        "total_requests": payload.requests,
        "summary": status_counts,
        "note": "Prometheus will scrape these request metrics at /metrics.",
    }


@demo_router.post("/service/trigger-incident")
async def trigger_service_incident(
    request: Request,
    mode: Literal["high_error", "high_latency"] = "high_error",
    requests: int = Query(default=15, ge=1, le=50),
):
    """One-click trigger: set failure mode and generate traffic to fire real Prometheus alerts."""
    await set_service_failure_mode(FailureModePayload(mode=mode, enabled=True))
    workload_res = await generate_service_workload(request, WorkloadPayload(requests=requests, concurrency=3))
    return {
        "status": "incident_triggered",
        "mode": mode,
        "workload": workload_res,
        "message": f"Sample service configured to [{mode}]. Traffic generated. Prometheus should observe the spike within 5-10s.",
    }


@demo_router.get("/prometheus/query")
async def query_prometheus_direct(
    query: str = Query(
        default='sum(rate(http_requests_total[1m])) by (service, status)',
        description="PromQL expression to query from Prometheus",
    )
):
    """Directly query live Prometheus metrics to verify Prometheus is scraping real services."""
    prom_urls = _resolve_prometheus_urls()
    async with httpx.AsyncClient(timeout=4.0) as client:
        for base_url in prom_urls:
            try:
                resp = await client.get(f"{base_url}/api/v1/query", params={"query": query})
                if resp.status_code == 200:
                    return {
                        "prometheus_url": base_url,
                        "query": query,
                        "data": resp.json().get("data", {}),
                    }
            except Exception:
                continue

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Prometheus is not currently reachable. Ensure Prometheus container is running on port 9090.",
    )
