"""Prometheus metrics instrumentation for aiops-its platform services."""

from __future__ import annotations

import time
from typing import Callable
from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    REGISTRY,
    generate_latest,
)

AIOPS_REGISTRY = CollectorRegistry(auto_describe=True)

# Use standard Prometheus metrics matching SRE conventions
http_requests_total = Counter(
    "http_requests_total",
    "Total count of HTTP requests processed",
    ["service", "method", "endpoint", "status"],
    registry=AIOPS_REGISTRY,
)

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency histogram in seconds",
    ["service", "method", "endpoint", "status"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=AIOPS_REGISTRY,
)


def get_metrics_response(registry: CollectorRegistry = AIOPS_REGISTRY) -> Response:
    """Generate Prometheus exposition format response."""
    return Response(content=generate_latest(registry), media_type=CONTENT_TYPE_LATEST)


def setup_metrics(app: FastAPI, service_name: str = "aiops-its-api") -> None:
    """Attach Prometheus middleware and /metrics route to a FastAPI application."""

    @app.middleware("http")
    async def prometheus_metrics_middleware(request: Request, call_next: Callable) -> Response:
        path = request.url.path
        # Exclude telemetry & internal health check endpoints to avoid metric recursion
        if path in ("/metrics", "/health/live", "/health/ready"):
            return await call_next(request)

        start_time = time.time()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception:
            status_code = 500
            raise
        finally:
            duration = time.time() - start_time
            # Normalize endpoint path to avoid cardinality explosion with path parameters
            endpoint = _normalize_endpoint(path)
            http_requests_total.labels(
                service=service_name,
                method=request.method,
                endpoint=endpoint,
                status=str(status_code),
            ).inc()
            http_request_duration_seconds.labels(
                service=service_name,
                method=request.method,
                endpoint=endpoint,
                status=str(status_code),
            ).observe(duration)

    @app.get("/metrics", include_in_schema=False)
    async def metrics_endpoint() -> Response:
        return get_metrics_response()


def _normalize_endpoint(path: str) -> str:
    """Reduce label cardinality for dynamic paths like /alerts/{id}."""
    parts = path.strip("/").split("/")
    if len(parts) >= 2 and parts[0] == "alerts":
        return "/alerts/{id}"
    if len(parts) >= 4 and parts[0] == "api" and parts[1] == "v1" and parts[2] == "alerts":
        return "/api/v1/alerts/{id}"
    return path
