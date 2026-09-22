from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.lab.domain import LabScenario
from aiops_its.lab.runner import LabProviderConfigurationError, LabRunner
from aiops_its.lab.models import LabRunModel
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.persistence import RcaRunModel


def _scenario(execution_mode: str = "fixture") -> LabScenario:
    data = {
        "suite_id": "aiopslab",
        "scenario_id": "database_failure",
        "public_metadata": {
            "name": "Database failure",
            "application": "Store",
            "problem_id": "problem-17",
            "service": "checkout",
            "environment": "production",
            "severity": "critical",
            "description": "Checkout requests fail.",
            "fault_type": "database_failure",
            "phase": "RCA",
        },
        "execution_mode": execution_mode,
        "signal_family": "metrics_and_logs",
        "expected_root_cause": "private database password was wrong",
    }
    if execution_mode == "fixture":
        data.update(
            {
                "log_type": "application_json",
                "fixture_observations": {
                    "metrics": [{"name": "error_ratio", "value": 0.9}],
                    "logs": [{"level": "ERROR", "message": "database request failed"}],
                },
            }
        )
    else:
        data["application_id"] = "hotel-reservation"
    return LabScenario.model_validate(data)


@pytest.mark.asyncio
async def test_fixture_runner_persists_benchmark_alert_and_queues_normal_rca() -> None:
    execution_mode = "fixture"
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        receipt = await LabRunner().start(
            session,
            _scenario(execution_mode),
            environment="staging",
        )
        alert = (await session.execute(select(AlertRecordModel))).scalar_one()
        run = (await session.execute(select(RcaRunModel))).scalar_one()

    assert receipt.accepted == 1
    assert receipt.run_id == alert.labels["benchmark_run_id"]
    assert receipt.execution_mode == execution_mode
    assert alert.environment == "staging"
    assert alert.labels == {
        "alertname": "AIOpsLabDatabaseFailure",
        "service": "checkout",
        "environment": "staging",
        "severity": "critical",
        "benchmark_suite": "aiopslab",
        "benchmark_scenario_id": "database_failure",
        "benchmark_problem_id": "problem-17",
        "benchmark_run_id": receipt.run_id,
        "benchmark_execution_mode": execution_mode,
        "signal_family": "metrics_and_logs",
        **({"log_type": "application_json"} if execution_mode == "fixture" else {}),
    }
    assert "expected_root_cause" not in alert.annotations
    assert "private database password" not in str(alert.annotations)
    assert run.alert_id == alert.id
    assert run.state == "QUEUED"
    await engine.dispose()


@pytest.mark.asyncio
async def test_telemetry_runner_queues_durable_run_without_manufacturing_alert() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        receipt = await LabRunner().start(session, _scenario("telemetry"), environment="staging")
        alerts = (await session.execute(select(AlertRecordModel))).scalars().all()
        rca_runs = (await session.execute(select(RcaRunModel))).scalars().all()
        lab_run = (await session.execute(select(LabRunModel))).scalar_one()

    assert receipt.execution_mode == "telemetry"
    assert alerts == []
    assert rca_runs == []
    assert lab_run.id == receipt.run_id
    assert lab_run.state == "QUEUED"
    await engine.dispose()


@pytest.mark.asyncio
async def test_runner_creates_a_unique_benchmark_run_id_per_start() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        first = await LabRunner().start(session, _scenario())
        second = await LabRunner().start(session, _scenario())

    assert first.run_id != second.run_id
    assert first.accepted == second.accepted == 1
    await engine.dispose()


@pytest.mark.parametrize("providers", [{}, {"fixture": object()}])
def test_runner_rejects_provider_registry_without_all_execution_modes(providers) -> None:
    with pytest.raises(
        LabProviderConfigurationError,
        match="fixture.*telemetry|telemetry.*fixture",
    ):
        LabRunner(providers=providers)


def test_runner_rejects_adapter_without_payload_builder() -> None:
    with pytest.raises(LabProviderConfigurationError, match="build_alertmanager_payload"):
        LabRunner(providers={"fixture": object(), "telemetry": object()})
