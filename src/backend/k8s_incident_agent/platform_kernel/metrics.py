"""Prometheus metrics instrumentation for k8s-incident-agent platform services."""

from __future__ import annotations

import time
from typing import Callable
from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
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

# Work queue observability metrics (strict bounded label cardinality)
ALLOWED_WORK_QUEUE_LABEL_NAMES = frozenset({"kind", "result", "channel", "phase"})
FORBIDDEN_WORK_QUEUE_LABEL_NAMES = frozenset({
    "alert_id",
    "run_id",
    "id",
    "work_id",
    "fingerprint",
    "service",
    "error",
    "error_code",
    "error_message",
    "last_error",
    "payload",
    "token",
    "dsn",
})

aiops_work_claim_total = Counter(
    "aiops_work_claim_total",
    "Total count of claimed work items",
    ["kind", "result"],
    registry=AIOPS_REGISTRY,
)

aiops_work_complete_total = Counter(
    "aiops_work_complete_total",
    "Total count of completed work items",
    ["kind", "result"],
    registry=AIOPS_REGISTRY,
)

aiops_work_recovered_total = Counter(
    "aiops_work_recovered_total",
    "Total count of recovered stale leases",
    ["kind"],
    registry=AIOPS_REGISTRY,
)

aiops_work_wake_total = Counter(
    "aiops_work_wake_total",
    "Total count of wake events and timeouts",
    ["result"],
    registry=AIOPS_REGISTRY,
)

aiops_work_queue_age_seconds = Histogram(
    "aiops_work_queue_age_seconds",
    "Queue age at claim time in seconds",
    ["kind"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 300.0),
    registry=AIOPS_REGISTRY,
)

aiops_work_duration_seconds = Histogram(
    "aiops_work_duration_seconds",
    "Work execution duration in seconds",
    ["kind", "result"],
    buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0),
    registry=AIOPS_REGISTRY,
)

aiops_notification_delivery_seconds = Histogram(
    "aiops_notification_delivery_seconds",
    "Notification delivery duration in seconds",
    ["channel", "phase", "result"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=AIOPS_REGISTRY,
)

# ----------------------------------------------------------------------
# Telegram Guided Command Center Prometheus Metrics (Bounded Cardinality)
# ----------------------------------------------------------------------
telegram_action_callback_total = Counter(
    "aiops_telegram_action_callback_total",
    "Telegram action callbacks",
    ["intent", "result"],
    registry=AIOPS_REGISTRY,
)

telegram_action_delivery_seconds = Histogram(
    "aiops_telegram_action_delivery_seconds",
    "Telegram action card delivery latency",
    ["operation", "result"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=AIOPS_REGISTRY,
)

telegram_command_total = Counter(
    "aiops_telegram_command_total",
    "Telegram command usage",
    ["command", "result"],
    registry=AIOPS_REGISTRY,
)

telegram_action_decision_seconds = Histogram(
    "aiops_telegram_action_decision_seconds",
    "Time from proposal to approve or reject",
    ["decision"],
    buckets=(1.0, 5.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0, 3600.0),
    registry=AIOPS_REGISTRY,
)

telegram_action_completion_seconds = Histogram(
    "aiops_telegram_action_completion_seconds",
    "Time from approval to terminal verification state",
    ["state"],
    buckets=(1.0, 5.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0),
    registry=AIOPS_REGISTRY,
)

# ----------------------------------------------------------------------
# AIOpsLab Operational Prometheus Metrics (Bounded Cardinality)
# ----------------------------------------------------------------------
ALL_TARGET_STATES = ("UNKNOWN", "PROVISIONING", "READY", "DEGRADED", "RECONCILING", "FAILED")

aiopslab_fleet_target_state = Gauge(
    "aiopslab_fleet_target_state",
    "Current state of target application (1 for active state, 0 for other states)",
    ["target", "state"],
    registry=AIOPS_REGISTRY,
)

aiopslab_reconcile_total = Counter(
    "aiopslab_reconcile_total",
    "Total count of target reconciliation executions",
    ["target", "outcome"],
    registry=AIOPS_REGISTRY,
)

aiopslab_session_active = Gauge(
    "aiopslab_session_active",
    "Count of active scenario sessions per target (forbidden to label by run_id)",
    ["target"],
    registry=AIOPS_REGISTRY,
)

aiopslab_recovery_total = Counter(
    "aiopslab_recovery_total",
    "Total count of scenario recoveries executed",
    ["target", "outcome"],
    registry=AIOPS_REGISTRY,
)

aiopslab_telemetry_age_seconds = Gauge(
    "aiopslab_telemetry_age_seconds",
    "Age of freshest canonical telemetry sample in seconds",
    ["target", "source"],
    registry=AIOPS_REGISTRY,
)


# ----------------------------------------------------------------------
# GALA+ Graph-Augmented RCA Prometheus Metrics (Bounded Cardinality)
# ----------------------------------------------------------------------
aiops_gala_phase_duration_seconds = Histogram(
    "aiops_gala_phase_duration_seconds",
    "GALA+ phase duration in seconds",
    ["phase"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 240.0),
    registry=AIOPS_REGISTRY,
)

aiops_gala_run_duration_seconds = Histogram(
    "aiops_gala_run_duration_seconds",
    "Total GALA+ RCA execution duration in seconds",
    ["status"],
    buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 240.0, 300.0),
    registry=AIOPS_REGISTRY,
)

aiops_gala_source_coverage = Gauge(
    "aiops_gala_source_coverage",
    "Availability coverage of input modality sources (1.0 active, 0.0 missing)",
    ["source"],
    registry=AIOPS_REGISTRY,
)

aiops_gala_rwr_convergence_total = Counter(
    "aiops_gala_rwr_convergence_total",
    "Total count of FC-ADL random walk with restart runs by convergence status",
    ["converged"],
    registry=AIOPS_REGISTRY,
)

aiops_gala_rwr_mass_error = Gauge(
    "aiops_gala_rwr_mass_error",
    "Probability mass conservation error observed during last FC-ADL RWR run",
    registry=AIOPS_REGISTRY,
)

aiops_gala_modality_agreement = Gauge(
    "aiops_gala_modality_agreement",
    "Modality agreement ratio for top candidate in last fusion execution",
    registry=AIOPS_REGISTRY,
)

aiops_gala_investigated_nodes = Gauge(
    "aiops_gala_investigated_nodes",
    "Number of graph services evaluated during last investigation phase",
    registry=AIOPS_REGISTRY,
)

aiops_gala_stop_reason_total = Counter(
    "aiops_gala_stop_reason_total",
    "Total count of graph investigation termination reasons",
    ["reason"],
    registry=AIOPS_REGISTRY,
)

aiops_gala_llm_attempts_total = Counter(
    "aiops_gala_llm_attempts_total",
    "Total count of GALA+ LLM invocation attempts by outcome",
    ["outcome"],
    registry=AIOPS_REGISTRY,
)

aiops_gala_llm_tokens_total = Counter(
    "aiops_gala_llm_tokens_total",
    "Total count of tokens consumed during GALA+ RCA by token type",
    ["token_type"],
    registry=AIOPS_REGISTRY,
)

aiops_gala_validation_failures_total = Counter(
    "aiops_gala_validation_failures_total",
    "Total count of structured output schema and citation validation failures",
    ["validator"],
    registry=AIOPS_REGISTRY,
)

aiops_gala_citation_failures_total = Counter(
    "aiops_gala_citation_failures_total",
    "Total count of invalid or unknown evidence citations rejected by reason",
    ["reason"],
    registry=AIOPS_REGISTRY,
)

aiops_llm_tokens_total = Counter(
    "aiops_llm_tokens_total",
    "Total LLM tokens consumed through LiteLLM, by model and direction (input/output)",
    ["model", "direction"],
    registry=AIOPS_REGISTRY,
)

aiops_llm_request_seconds = Histogram(
    "aiops_llm_request_seconds",
    "LiteLLM completion latency in seconds",
    ["model"],
    buckets=(0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 30.0, 60.0, 120.0),
    registry=AIOPS_REGISTRY,
)


def record_llm_usage(model: str, input_tokens: int, output_tokens: int, seconds: float) -> None:
    """One LiteLLM completion; the ITS benchmark diffs these counters per case."""
    aiops_llm_tokens_total.labels(model=model, direction="input").inc(max(0, input_tokens))
    aiops_llm_tokens_total.labels(model=model, direction="output").inc(max(0, output_tokens))
    aiops_llm_request_seconds.labels(model=model).observe(max(0.0, seconds))


def record_target_state(target: str, current_state: str) -> None:
    """Helper to set current target state gauge values atomically."""
    for s in ALL_TARGET_STATES:
        val = 1.0 if s == current_state else 0.0
        aiopslab_fleet_target_state.labels(target=target, state=s).set(val)


def get_metrics_response(registry: CollectorRegistry = AIOPS_REGISTRY) -> Response:
    """Generate Prometheus exposition format response."""
    return Response(content=generate_latest(registry), media_type=CONTENT_TYPE_LATEST)


def setup_metrics(app: FastAPI, service_name: str = "k8s-incident-agent-api") -> None:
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
