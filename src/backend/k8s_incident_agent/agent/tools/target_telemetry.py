"""Target-bounded, source-routed telemetry tools for metrics, logs, and traces."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult
from k8s_incident_agent.targets.models import OperationalTargetContext
from k8s_incident_agent.targets.telemetry import TargetTelemetryClient, TelemetryAdapterFactory


class _StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class QueryTargetMetricsArgs(_StrictArgs):
    signal: str = Field(
        ...,
        description="Canonical telemetry signal name to query (e.g. 'errors', 'traffic', 'latency_p95', 'saturation').",
    )
    service: str | None = Field(
        default=None,
        description="Optional service name belonging to the active target application.",
    )
    start: str | None = Field(
        default=None,
        description="Optional start ISO-8601 timestamp for time-range query.",
    )
    end: str | None = Field(
        default=None,
        description="Optional end ISO-8601 timestamp for time-range query.",
    )
    step_seconds: int = Field(
        default=15,
        ge=1,
        le=3600,
        description="Resolution step in seconds.",
    )


class QueryTargetLogsArgs(_StrictArgs):
    service: str = Field(
        ...,
        description="Service name belonging to the active target application to query logs for.",
    )
    query: str | None = Field(
        default=None,
        description="Optional log query filter or search pattern.",
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=500,
        description="Maximum number of log lines to retrieve.",
    )
    start: str | None = Field(
        default=None,
        description="Optional start ISO-8601 timestamp.",
    )
    end: str | None = Field(
        default=None,
        description="Optional end ISO-8601 timestamp.",
    )


class QueryTargetTracesArgs(_StrictArgs):
    service: str | None = Field(
        default=None,
        description="Service name belonging to the active target application.",
    )
    operation: str | None = Field(
        default=None,
        description="Operation or endpoint name.",
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of trace records to return.",
    )
    start: str | None = Field(
        default=None,
        description="Optional start ISO-8601 timestamp.",
    )
    end: str | None = Field(
        default=None,
        description="Optional end ISO-8601 timestamp.",
    )


class QueryTargetMetricsTool(AgentTool):
    name = "query_target_metrics"
    description = (
        "Query telemetry metrics strictly scoped to the active operational target. "
        "Accepts canonical signal names (traffic, errors, latency_p95, saturation)."
    )
    args_schema = QueryTargetMetricsArgs

    def __init__(
        self,
        context: OperationalTargetContext,
        client: Any | None = None,
    ) -> None:
        self.context = context
        self.client = client or TelemetryAdapterFactory().get_client(
            context.telemetry_source_id, context.namespace
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        signal = kwargs["signal"]
        service = kwargs.get("service")
        start = kwargs.get("start")
        end = kwargs.get("end")
        step_seconds = kwargs.get("step_seconds", 15)

        if service and service not in self.context.service_ids:
            return ToolResult(
                status="error",
                summary=f"Service '{service}' is not part of target '{self.context.target_id}'. Allowed services: {self.context.service_ids}",
                error="ServiceNotInTarget",
            )

        labels = {"namespace": self.context.namespace}
        if service:
            labels["app"] = service

        query = f'{signal}{{namespace="{self.context.namespace}"}}'
        if service:
            query = f'{signal}{{namespace="{self.context.namespace}", app="{service}"}}'

        items = await self.client.query_metric(
            query=query,
            labels=labels,
            start=start,
            end=end,
            step=step_seconds,
        )

        now = datetime.now(timezone.utc).isoformat()
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Queried metric '{signal}' for target '{self.context.target_id}' in namespace '{self.context.namespace}'. Found {len(items)} item(s).",
            data={
                "target_id": self.context.target_id,
                "source_id": self.context.telemetry_source_id,
                "signal": signal,
                "service": service,
                "namespace": self.context.namespace,
                "start": start,
                "end": end,
                "observed_at": now,
                "items": items,
            },
        )


class QueryTargetLogsTool(AgentTool):
    name = "query_target_logs"
    description = (
        "Search and retrieve logs strictly scoped to the active operational target's namespace and allowlisted services."
    )
    args_schema = QueryTargetLogsArgs

    def __init__(
        self,
        context: OperationalTargetContext,
        client: Any | None = None,
    ) -> None:
        self.context = context
        self.client = client or TelemetryAdapterFactory().get_client(
            context.telemetry_source_id, context.namespace
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        service = kwargs["service"]
        query_filter = kwargs.get("query")
        limit = kwargs.get("limit", 50)
        start = kwargs.get("start")
        end = kwargs.get("end")

        if service not in self.context.service_ids:
            return ToolResult(
                status="error",
                summary=f"Service '{service}' is not in allowlisted services for target '{self.context.target_id}'. Allowed: {self.context.service_ids}",
                error="ServiceNotInTarget",
            )

        labels = {"namespace": self.context.namespace, "app": service}
        logql = f'{{namespace="{self.context.namespace}", app="{service}"}}'
        if query_filter:
            logql += f' |= "{query_filter}"'

        items = await self.client.query_logs(
            logql=logql,
            labels=labels,
            start=start,
            end=end,
            limit=limit,
        )

        now = datetime.now(timezone.utc).isoformat()
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Queried logs for service '{service}' in target '{self.context.target_id}'. Found {len(items)} log line(s).",
            data={
                "target_id": self.context.target_id,
                "source_id": self.context.telemetry_source_id,
                "service": service,
                "namespace": self.context.namespace,
                "start": start,
                "end": end,
                "observed_at": now,
                "items": items,
            },
        )


class QueryTargetTracesTool(AgentTool):
    name = "query_target_traces"
    description = (
        "Retrieve traces scoped to the active operational target's namespace and services."
    )
    args_schema = QueryTargetTracesArgs

    def __init__(
        self,
        context: OperationalTargetContext,
        client: Any | None = None,
    ) -> None:
        self.context = context
        self.client = client or TelemetryAdapterFactory().get_client(
            context.telemetry_source_id, context.namespace
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        service = kwargs.get("service")
        operation = kwargs.get("operation")
        limit = kwargs.get("limit", 20)
        start = kwargs.get("start")
        end = kwargs.get("end")

        if service and service not in self.context.service_ids:
            return ToolResult(
                status="error",
                summary=f"Service '{service}' is not part of target '{self.context.target_id}'.",
                error="ServiceNotInTarget",
            )

        query_result = await self.client.query_traces_result(
            service=service or self.context.application_id,
            operation=operation,
            start=start,
            end=end,
            limit=limit,
        )
        items = list(query_result.traces)

        now = datetime.now(timezone.utc).isoformat()
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Queried traces for target '{self.context.target_id}'. Found {len(items)} trace(s).",
            data={
                "target_id": self.context.target_id,
                "source_id": self.context.telemetry_source_id,
                "service": service or self.context.application_id,
                "operation": operation,
                "start": start,
                "end": end,
                "observed_at": now,
                "items": items,
                "unavailable_reason": query_result.unavailable_reason,
            },
        )
