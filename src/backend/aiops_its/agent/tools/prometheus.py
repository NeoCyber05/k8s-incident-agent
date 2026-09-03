"""Standardized Prometheus metric query tool for AI Agent.

Adheres to Chapter 2 of DEVOPS_AI_AGENT_SYNTHESIS:
- Verb_noun name: query_prometheus_metric
- Pydantic schema with descriptive fields
- Safe error and empty results handling
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field

from aiops_its.agent.tools.base import AgentTool, ToolResult
from aiops_its.rca.evidence import PrometheusEvidenceClient


class QueryPrometheusArgs(BaseModel):
    template_id: str = Field(
        ...,
        description="ID of the metric query template to execute (e.g. 'http_requests_5xx_rate', 'container_cpu_usage', 'container_memory_usage').",
    )
    service: str = Field(
        ...,
        description="Target service name to query metrics for (e.g. 'checkout', 'payment-service').",
    )
    environment: str = Field(
        default="prod",
        description="Deployment environment name (e.g. 'prod', 'staging', 'test').",
    )
    application: Optional[str] = Field(
        default=None,
        description="Optional application cluster or component name.",
    )
    duration_minutes: int = Field(
        default=15,
        description="Time window duration in minutes to look back from current time.",
    )


class QueryPrometheusTool(AgentTool):
    name = "query_prometheus_metric"
    description = (
        "Query time-series metrics from Prometheus using configured query templates. "
        "Returns observed metric values and time ranges for Root Cause Analysis."
    )
    args_schema = QueryPrometheusArgs

    def __init__(self, prom_client: Optional[PrometheusEvidenceClient] = None):
        self.prom_client = prom_client or PrometheusEvidenceClient()

    async def execute(self, **kwargs: Any) -> ToolResult:
        template_id: str = kwargs["template_id"]
        service: str = kwargs["service"]
        environment: str = kwargs.get("environment", "prod")
        application: str = kwargs.get("application") or service
        duration_minutes: int = kwargs.get("duration_minutes", 15)

        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(minutes=duration_minutes)

        params: Dict[str, str] = {
            "service": service,
            "environment": environment,
            "application": application,
        }

        items = await self.prom_client.query(template_id, params, start_time, end_time)
        if not items:
            return ToolResult(
                status="empty",
                summary=f"No metric data found for template '{template_id}' on service '{service}'.",
                data={"template_id": template_id, "service": service, "items_count": 0},
            )

        return ToolResult(
            status="success",
            summary=f"Successfully queried metric '{template_id}' for '{service}'. Retrieved {len(items)} evidence item(s).",
            data={
                "template_id": template_id,
                "service": service,
                "items_count": len(items),
                "excerpt": items[0].redacted_excerpt,
            },
            evidence_items=items,
        )
