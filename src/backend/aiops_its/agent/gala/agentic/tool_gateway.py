"""Read-only, scope-enforcing tool access for GALA+ investigator agents."""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Iterable

from aiops_its.agent.tools.base import AgentTool, ToolRegistry, ToolResult

from ..models import DependencyGraph, DiagnosticBundle, ServiceKey
from .schemas import AgentToolCall

INSPECT_BUNDLE_TOOL = "inspect_service_bundle"

DEFAULT_AGENT_TOOLS: tuple[str, ...] = (
    "query_prometheus_metric",
    "query_loki_logs",
    "query_traces",
    "query_target_metrics",
    "query_target_logs",
    "query_target_traces",
    "search_runbooks",
    "inspect_kubernetes_workloads",
    "inspect_kubernetes_events",
    "inspect_kubernetes_service",
    "locate_its_upstream_failure",
    "inspect_its_topology",
    "query_its_metric_history",
    "query_its_device_events",
)

_SAMPLE_SIZE = 10

# Tool args that name a graph node; each must stay inside the investigation scope.
SCOPE_ARGS: tuple[str, ...] = ("service", "node_id")


class ScopedToolGateway:
    def __init__(
        self,
        registry: ToolRegistry,
        *,
        environment: str,
        graph: DependencyGraph | None,
        bundle_builder: Callable[[ServiceKey], DiagnosticBundle],
        allowed_tools: Iterable[str] = DEFAULT_AGENT_TOOLS,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._registry = registry
        self._environment = environment
        self._services = {k.service_name: k for k in (graph.nodes if graph else ())}
        self._bundle_builder = bundle_builder
        self._allowed = tuple(allowed_tools)
        self._timeout = timeout_seconds

    def _tool(self, name: str) -> AgentTool | None:
        if name not in self._allowed:
            return None
        tool = self._registry.get(name)
        if tool is None or getattr(tool, "mode", "read") != "read":
            return None
        return tool

    def describe(self) -> list[dict[str, Any]]:
        """Tool catalog for the decision prompt (``environment`` is pinned, so not advertised)."""
        catalog: list[dict[str, Any]] = [
            {
                "name": INSPECT_BUNDLE_TOOL,
                "description": "Read the pre-collected diagnostic bundle (logs, spans, metrics, evidence IDs) of an in-scope service.",
                "parameters": {"service": {"type": "string"}},
            }
        ]
        for name in self._allowed:
            tool = self._tool(name)
            if tool is not None:
                properties = dict(tool.args_schema.model_json_schema().get("properties", {}))
                properties.pop("environment", None)
                catalog.append({"name": tool.name, "description": tool.description, "parameters": properties})
        return catalog

    async def execute(self, call: AgentToolCall, *, focus: ServiceKey, scope: set[str]) -> ToolResult:
        """Run one agent tool call; every failure comes back as an error ToolResult, never an exception."""
        try:
            return await self._execute(call, focus=focus, scope=scope)
        except Exception as exc:
            return ToolResult(
                status="error",
                summary=f"Tool '{call.name}' failed: {str(exc)[:200]}",
                error="ToolGatewayError",
            )

    async def _execute(self, call: AgentToolCall, *, focus: ServiceKey, scope: set[str]) -> ToolResult:
        for arg in SCOPE_ARGS:
            if arg in call.args:
                value = call.args[arg]
                if not isinstance(value, str) or value not in scope:
                    return ToolResult(
                        status="error",
                        summary=f"{arg}={repr(value)[:100]} is outside the investigation scope {sorted(scope)}.",
                        error="OutOfScope",
                    )

        if call.name == INSPECT_BUNDLE_TOOL:
            return self._inspect_bundle(call.args.get("service", focus.service_name), focus)

        tool = self._tool(call.name)
        if tool is None:
            return ToolResult(
                status="error",
                summary=f"Tool '{call.name}' is not available to investigator agents.",
                error="ToolNotAllowed",
            )
        args = dict(call.args)
        fields = tool.args_schema.model_fields
        if "service" in fields and "service" not in args:
            args["service"] = focus.service_name
        if "environment" in fields:
            args["environment"] = self._environment
        try:
            return await asyncio.wait_for(tool.safe_execute(**args), timeout=self._timeout)
        except asyncio.TimeoutError:
            return ToolResult(
                status="error",
                summary=f"Tool '{call.name}' timed out after {self._timeout:g}s.",
                error="ToolTimeout",
            )

    def _inspect_bundle(self, service: str, focus: ServiceKey) -> ToolResult:
        key = self._services.get(service)
        if key is None and service == focus.service_name:
            key = focus  # the focus may sit outside the dependency graph
        if key is None:
            return ToolResult(
                status="error",
                summary=f"Service '{service}' is not in the dependency graph.",
                error="UnknownService",
            )
        bundle = self._bundle_builder(key)
        return ToolResult(
            status="success",
            summary=(
                f"Diagnostic bundle for {service}: {len(bundle.metrics)} metric series, "
                f"{len(bundle.logs)} logs, {len(bundle.trace_spans)} spans."
            ),
            data={
                "service": service,
                "evidence_ids": sorted(set(bundle.evidence_ids) | set(bundle.supporting_evidence_ids)),
                "missing_information": list(bundle.missing_information),
                "logs_sample": [
                    {"severity": log.severity, "message": log.message, "evidence_id": log.evidence_id}
                    for log in bundle.logs[:_SAMPLE_SIZE]
                ],
                "trace_spans_sample": [
                    {
                        "operation": span.operation,
                        "duration_ms": span.duration_ms,
                        "error": span.error,
                        "evidence_id": span.evidence_id,
                    }
                    for span in bundle.trace_spans[:_SAMPLE_SIZE]
                ],
            },
        )
