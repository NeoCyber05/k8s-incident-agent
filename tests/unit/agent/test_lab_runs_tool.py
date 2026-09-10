from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.agent.tools.lab_runs import InspectLabRunsTool
from aiops_its.lab.models import LabRun, LabRunModel, LabRunState
from aiops_its.platform_kernel.database import Base


@pytest.mark.asyncio
async def test_inspect_lab_runs_reports_fault_and_alert_state() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    run = LabRun.create(
        suite_id="aiopslab",
        scenario_id="k8s_target_port_misconfig",
        application_id="social-network",
        problem_id="problem-1",
        namespace="social-network",
        telemetry_source="aiopslab",
        environment="production",
        execution_mode="telemetry",
        now=datetime(2026, 9, 9, tzinfo=timezone.utc),
    )
    run.state = LabRunState.ALERT_DETECTED
    run.fault_injected = True
    run.alert_id = "alert-123"
    async with factory() as session:
        session.add(LabRunModel.from_domain(run))
        await session.commit()

    result = await InspectLabRunsTool(factory).execute(limit=5)

    assert result.status == "success"
    assert result.data["runs"][0]["scenario_id"] == "k8s_target_port_misconfig"
    assert result.data["runs"][0]["fault_injected"] is True
    assert result.data["runs"][0]["alert_id"] == "alert-123"
    assert "ALERT_DETECTED" in result.summary
    await engine.dispose()


def test_inspect_lab_runs_cannot_hide_terminal_simulation_failures() -> None:
    schema = InspectLabRunsTool.args_schema.model_json_schema()

    assert "active_only" not in schema["properties"]
