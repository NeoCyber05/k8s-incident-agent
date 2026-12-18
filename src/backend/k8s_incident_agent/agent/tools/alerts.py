"""Current Prometheus/Alertmanager observation tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.actions.executors.base import redact_executor_output
from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult


class InspectActiveAlertsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    service: str | None = Field(default=None, max_length=128)
    limit: int = Field(default=20, ge=1, le=100)


class InspectActiveAlertsTool(AgentTool):
    name = "inspect_active_alerts"
    description = (
        "Inspect currently firing Prometheus or Alertmanager alerts. "
        "Returns bounded alert names, states, and services without classification labels."
    )
    args_schema = InspectActiveAlertsArgs

    def __init__(self, alert_client: Any) -> None:
        self.alert_client = alert_client

    async def execute(self, **kwargs: Any) -> ToolResult:
        payload = await self.alert_client.list_active(**kwargs)
        items = list((payload or {}).get("items") or payload or [])
        items = [redact_executor_output(item) for item in items][: int(kwargs.get("limit") or 20)]
        for item in items:
            if isinstance(item, dict):
                item.pop("environment", None)
                item.pop("execution_mode", None)
                item.pop("is_production", None)
                item.pop("is_lab", None)
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Found {len(items)} active alert(s).",
            data={"items": items},
        )
