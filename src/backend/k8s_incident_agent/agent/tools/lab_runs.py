"""Read-only inspection of durable simulation runs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.platform_kernel.mongo import open_db

from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database


class InspectLabRunsArgs(BaseModel):
    limit: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Maximum number of most recently updated simulation runs to inspect.",
    )


class InspectLabRunsTool(AgentTool):
    name = "inspect_lab_runs"
    description = (
        "Inspect durable AIOpsLab simulation runs, including lifecycle state, fault injection, "
        "detected alert, RCA, recovery, and failure status. Use for questions about simulations, "
        "lab scenarios, injected faults, or incidents created from the simulation page."
    )
    args_schema = InspectLabRunsArgs

    def __init__(self, session_factory: Any = None) -> None:
        self.session_factory = session_factory

    async def execute(self, **kwargs: Any) -> ToolResult:
        limit = int(kwargs.get("limit", 5))

        async with open_db(self.session_factory) as db:
            docs = [d async for d in db.lab_runs.find({}).sort("updated_at", -1).limit(limit)]

        runs = [
            {
                "run_id": doc.get("_id") or doc.get("id"),
                "suite_id": doc.get("suite_id"),
                "scenario_id": doc.get("scenario_id"),
                "application_id": doc.get("application_id"),
                "environment": doc.get("environment"),
                "execution_mode": doc.get("execution_mode"),
                "state": doc.get("state"),
                "fault_injected": doc.get("fault_injected"),
                "recovery_status": doc.get("recovery_status"),
                "failure_code": doc.get("failure_code"),
                "alert_id": doc.get("alert_id"),
                "rca_run_id": doc.get("rca_run_id"),
                "updated_at": doc.get("updated_at").isoformat() if hasattr(doc.get("updated_at"), "isoformat") else str(doc.get("updated_at", "")),
            }
            for doc in docs
        ]
        if not runs:
            return ToolResult(
                status="empty",
                summary="No recent simulation runs were found.",
                data={"runs": []},
            )

        summaries = [
            (
                f"{run['scenario_id']}: state={run['state']}, "
                f"fault_injected={run['fault_injected']}, alert_id={run['alert_id'] or 'none'}, "
                f"recovery={run['recovery_status']}, failure={run['failure_code'] or 'none'}"
            )
            for run in runs
        ]
        return ToolResult(
            status="success",
            summary=f"Found {len(runs)} simulation run(s). " + "; ".join(summaries),
            data={"runs": runs},
        )
