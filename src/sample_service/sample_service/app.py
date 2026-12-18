import asyncio
import time
import uuid
from typing import Literal
from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response as PlainResponse
from opentelemetry import trace
from opentelemetry.propagate import extract
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel, Field

from sample_service.metrics import MetricsTracker
from sample_service.logging import setup_logger
from sample_service.tracing import setup_tracing

logger = setup_logger()


class FailureModeRequest(BaseModel):
    mode: Literal["normal", "high_error", "high_latency"] = Field(
        ..., description="Failure mode to enable"
    )
    enabled: bool = True


class FailureModeState:
    def __init__(self):
        self.current_mode: str = "normal"
        self.enabled: bool = True

    def set_mode(self, mode: str, enabled: bool = True):
        self.current_mode = mode if enabled else "normal"
        self.enabled = enabled


def create_app(
    service_name: str = "sample-service",
    environment: str = "development",
    metrics_tracker: MetricsTracker | None = None,
    tracer: trace.Tracer | None = None,
) -> FastAPI:
    tracer = tracer or setup_tracing(service_name, environment)
    app = FastAPI(title=service_name, version="0.1.0")

    tracker = metrics_tracker if metrics_tracker is not None else MetricsTracker(service_name=service_name)
    state = FailureModeState()

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "type": "https://errors.aiops.dev/validation-error",
                "title": "Unprocessable Entity",
                "status": 422,
                "detail": str(exc),
                "errors": exc.errors(),
                "instance": str(request.url.path),
            },
        )

    @app.middleware("http")
    async def metrics_and_logging_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id", str(uuid.uuid4()))
        start_time = time.time()

        request.state.request_id = request_id

        if request.url.path in ("/metrics", "/health", "/demo/failure-mode"):
            return await call_next(request)

        with tracer.start_as_current_span(
            f"{request.method} {request.url.path}", kind=SpanKind.SERVER,
            context=extract(dict(request.headers)),
            attributes={"cloud.application": "k8s-incident-agent-local", "deployment.environment": environment,
                        "service.namespace": "development"},
        ) as span:
            span.set_attribute("http.method", request.method)
            span.set_attribute("http.route", request.url.path)
            response = await call_next(request)
            span.set_attribute("http.status_code", response.status_code)
            if response.status_code >= 500:
                span.set_status(Status(StatusCode.ERROR, f"HTTP {response.status_code}"))

            duration = time.time() - start_time
            duration_ms = round(duration * 1000, 2)

            tracker.record_request(response.status_code, duration)
            logger.info(
                f"{request.method} {request.url.path} -> {response.status_code} ({duration_ms}ms)",
                extra={
                    "request_id": request_id,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )

        response.headers["X-Request-Id"] = request_id
        return response

    @app.get("/health")
    async def health_check():
        return {"status": "ok", "service": service_name, "environment": environment}

    @app.get("/metrics")
    async def get_metrics():
        return PlainResponse(
            content=tracker.generate_metrics_response(),
            media_type=tracker.content_type,
        )

    @app.post("/demo/failure-mode")
    async def set_failure_mode(payload: FailureModeRequest):
        state.set_mode(payload.mode, payload.enabled)
        logger.info(
            f"Failure mode switched to: {state.current_mode}",
            extra={"mode": state.current_mode, "enabled": state.enabled},
        )
        return {
            "status": "success",
            "current_mode": state.current_mode,
            "enabled": state.enabled,
        }

    @app.post("/demo/load")
    async def trigger_load(requests: int = 10, concurrency: int = 2):
        """Simulate local workload generator."""
        async def mock_call():
            if state.current_mode == "high_latency":
                await asyncio.sleep(1.2)
                return 200
            elif state.current_mode == "high_error":
                return 500
            await asyncio.sleep(0.01)
            return 200

        results = []
        for _ in range(requests):
            res = await mock_call()
            results.append(res)

        return {"generated_requests": requests, "statuses": results}

    @app.get("/work")
    async def do_work(request: Request):
        req_id = getattr(request.state, "request_id", "unknown")

        with tracer.start_as_current_span("db.query", kind=SpanKind.INTERNAL) as db_span:
            db_span.set_attribute("demo.simulated", True)

            if state.current_mode == "high_error":
                logger.error(
                    "Database connection pool exhausted: timeout waiting for connection after 3000ms",
                    extra={
                        "request_id": req_id,
                        "error_type": "DBConnectionPoolTimeout",
                        "path": "/work",
                        "status_code": 500,
                    },
                )
                db_span.add_event(
                    "exception",
                    {
                        "exception.type": "DBConnectionPoolTimeout",
                        "exception.message": "timeout waiting for connection after 3000ms",
                    },
                )
                db_span.set_status(Status(StatusCode.ERROR, "DBConnectionPoolTimeout"))
                return JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content={
                        "type": "https://errors.aiops.dev/db-connection-pool-timeout",
                        "title": "Internal Server Error",
                        "status": 500,
                        "detail": "Database connection pool exhausted: timeout waiting for connection after 3000ms",
                        "instance": "/work",
                        "error": "DBConnectionPoolTimeout",
                    },
                )

            if state.current_mode == "high_latency":
                # Sleep 1.2s to trigger latency histogram quantile threshold (> 1s)
                await asyncio.sleep(1.2)
                return {
                    "status": "completed",
                    "mode": "high_latency",
                    "message": "Work processed with high latency",
                }

            # Normal mode
            await asyncio.sleep(0.01)
            return {"status": "completed", "mode": "normal", "message": "Work processed successfully"}

    return app


app = create_app()
