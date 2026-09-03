"""Standardized Loki log search tool for AI Agent.

Adheres to Chapter 2 & Chapter 3 of DEVOPS_AI_AGENT_SYNTHESIS:
- Verb_noun name: query_loki_logs
- Pydantic schema with descriptive fields
- Log redaction and semantic excerpt formatting
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from pydantic import BaseModel, Field

from aiops_its.agent.tools.base import AgentTool, ToolResult
from aiops_its.rca.evidence import LokiEvidenceClient


class QueryLokiArgs(BaseModel):
    service: str = Field(
        ...,
        description="Target service name to query logs for (e.g. 'checkout', 'payment-service').",
    )
    template_id: str = Field(
        default="error_logs",
        description="Log query template to run (e.g. 'error_logs', 'all_logs', 'exceptions').",
    )
    environment: str = Field(
        default="prod",
        description="Deployment environment name (e.g. 'prod', 'staging', 'test').",
    )
    log_type: Optional[str] = Field(
        default=None,
        description="Optional log profile type matching workload format (e.g. 'json_app', 'syslog', 'raw_text').",
    )
    duration_minutes: int = Field(
        default=15,
        description="Time window duration in minutes to look back from current time.",
    )


class QueryLokiTool(AgentTool):
    name = "query_loki_logs"
    description = (
        "Search and retrieve logs from Loki with automatic secret redaction. "
        "Useful for investigating error stack traces, exception messages, and service logs."
    )
    args_schema = QueryLokiArgs

    def __init__(self, loki_client: Optional[LokiEvidenceClient] = None):
        self.loki_client = loki_client or LokiEvidenceClient()

    async def execute(self, **kwargs: Any) -> ToolResult:
        service: str = kwargs["service"]
        template_id: str = kwargs.get("template_id", "error_logs")
        environment: str = kwargs.get("environment", "prod")
        log_type: Optional[str] = kwargs.get("log_type")
        duration_minutes: int = kwargs.get("duration_minutes", 15)

        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(minutes=duration_minutes)

        params: Dict[str, str] = {
            "service": service,
            "environment": environment,
        }
        if log_type:
            params["log_type"] = log_type

        try:
            items = await self.loki_client.query(
                template_id,
                params,
                start_time,
                end_time,
                log_type=log_type,
            )
        except TypeError as ex:
            if "log_type" not in str(ex):
                raise
            items = await self.loki_client.query(template_id, params, start_time, end_time)

        if not items:
            return ToolResult(
                status="empty",
                summary=f"No logs found for service '{service}' with template '{template_id}'.",
                data={"service": service, "template_id": template_id, "items_count": 0},
            )

        return ToolResult(
            status="success",
            summary=f"Successfully queried logs for '{service}'. Retrieved {len(items)} log evidence item(s).",
            data={
                "service": service,
                "template_id": template_id,
                "items_count": len(items),
                "excerpt": items[0].redacted_excerpt[:500],
            },
            evidence_items=items,
        )
