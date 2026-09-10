"""Read-only inspection of durable simulation runs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.agent.tools.base import AgentTool, ToolResult
from aiops_its.lab.models import LabRunModel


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

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    async def execute(self, **kwargs: Any) -> ToolResult:
        limit = int(kwargs.get("limit", 5))
        statement = select(LabRunModel).order_by(LabRunModel.updated_at.desc()).limit(limit)

        async with self.session_factory() as session:
            rows = (await session.execute(statement)).scalars().all()

        runs = [
            {
                "run_id": row.id,
                "suite_id": row.suite_id,
                "scenario_id": row.scenario_id,
                "application_id": row.application_id,
                "environment": row.environment,
                "execution_mode": row.execution_mode,
                "state": row.state,
                "fault_injected": row.fault_injected,
                "recovery_status": row.recovery_status,
                "failure_code": row.failure_code,
                "alert_id": row.alert_id,
                "rca_run_id": row.rca_run_id,
                "updated_at": row.updated_at.isoformat(),
            }
            for row in rows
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
