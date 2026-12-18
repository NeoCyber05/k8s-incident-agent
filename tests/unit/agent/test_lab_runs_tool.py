from __future__ import annotations

from datetime import datetime, timezone

import pytest
from tests.mongo_seed import seed, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.agent.tools.lab_runs import InspectLabRunsTool
from k8s_incident_agent.lab.models import LabRun, LabRunModel, LabRunState


@pytest.mark.asyncio
async def test_inspect_lab_runs_reports_fault_and_alert_state(mongo_session_factory) -> None:
    factory = mongo_session_factory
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
        await seed(session, LabRunModel.from_domain(run))
        await flush(session)

    result = await InspectLabRunsTool(factory).execute(limit=5)

    assert result.status == "success"
    assert result.data["runs"][0]["scenario_id"] == "k8s_target_port_misconfig"
    assert result.data["runs"][0]["fault_injected"] is True
    assert result.data["runs"][0]["alert_id"] == "alert-123"
    assert "ALERT_DETECTED" in result.summary


def test_inspect_lab_runs_cannot_hide_terminal_simulation_failures() -> None:
    schema = InspectLabRunsTool.args_schema.model_json_schema()

    assert "active_only" not in schema["properties"]
