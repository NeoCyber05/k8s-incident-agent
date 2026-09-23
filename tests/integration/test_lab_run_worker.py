from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.lab.models import LabRun, LabRunState, RecoveryStatus
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.worker import LabRunWorker
from aiops_its.lab.runtime_client import AIOpsLabRuntimeError
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository


class FakeRuntime:
    state = "PREPARING"
    target_state = "READY"
    recover_calls = 0

    def __init__(self) -> None:
        self.start_calls: list[Any] = []
        self.receipt: dict[str, Any] | None = None

    async def start(self, problem_id: str):
        self.start_calls.append(problem_id)
        return {"run_id": "runtime-1", "state": "PREPARING", "fault_injected": False}

    async def start_experiment(self, request: dict[str, Any]):
        self.start_calls.append(request)
        return {"lab_run_id": request["lab_run_id"], "run_id": request["lab_run_id"], "phase": "FAULT_ACTIVE"}

    async def get(self, run_id: str):
        return {"run_id": run_id, "state": self.state, "fault_injected": self.state == "FAULT_ACTIVE"}

    async def get_experiment(self, lab_run_id: str):
        return {"lab_run_id": lab_run_id, "phase": self.state, "mutation_attempted": self.state == "FAULT_ACTIVE"}

    async def recover(self, run_id: str):
        self.recover_calls += 1
        return {"run_id": run_id, "state": "RECOVERED", "fault_injected": True}

    async def recover_experiment(self, lab_run_id: str):
        self.recover_calls += 1
        return {"lab_run_id": lab_run_id, "phase": "RECOVERED"}


class UnreachableRuntime(FakeRuntime):
    async def start(self, problem_id: str):
        raise AIOpsLabRuntimeError("runtime is unreachable", code="RUNTIME_UNREACHABLE")

    async def start_experiment(self, request: dict[str, Any]):
        raise AIOpsLabRuntimeError("runtime is unreachable", code="RUNTIME_UNREACHABLE")


def make_run() -> LabRun:
    return LabRun.create(
        suite_id="aiopslab", scenario_id="hotel", application_id="hotel-reservation",
        problem_id="misconfig_app_hotel_res-detection-1", namespace="test-hotel-reservation",
        telemetry_source="aiopslab-cluster", environment="production", execution_mode="telemetry",
    )


@pytest.fixture
async def factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    yield session_factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_worker_observes_real_alert_and_rca_then_recovers(factory) -> None:
    runtime = FakeRuntime()
    async with factory() as session:
        run = make_run()
        await LabRunRepository(session).create(run)
    worker = LabRunWorker(factory, runtime)

    await worker.process(run.id)
    runtime.state = "FAULT_ACTIVE"
    await worker.process(run.id)

    async with factory() as session:
        observed = await LabRunRepository(session).get(run.id)
        assert observed.state is LabRunState.OBSERVING
        assert observed.fault_injected is True
        alert = AlertRecord.raise_alert(
            fingerprint="real-alert", alert_name="AIOpsLabHighErrorRatio",
            service="geo", environment="production", severity="critical",
            starts_at=datetime.now(timezone.utc),
            labels={"application": "hotel-reservation", "namespace": "test-hotel-reservation",
                    "telemetry_source": "aiopslab-cluster"},
        )
        await AlertRepository(session).save(alert)
        rca = RcaRun.create(alert_id=alert.id, analysis_version=1)
        await RcaRepository(session).save_run(rca)
        await session.commit()

    await worker.process(run.id)
    await worker.process(run.id)
    async with factory() as session:
        current = await LabRunRepository(session).get(run.id)
        assert current.state is LabRunState.RCA_RUNNING
        rca = await RcaRepository(session).get_latest_run_for_alert(current.alert_id)
        assert rca is not None
        rca.state = RcaState.COMPLETED
        await RcaRepository(session).save_run(rca)
        alert = await AlertRepository(session).get_by_id(current.alert_id)
        alert.apply_resolved(datetime.now(timezone.utc))
        await AlertRepository(session).save(alert)
        await session.commit()

    await worker.process(run.id)
    await worker.process(run.id)
    async with factory() as session:
        recovered = await LabRunRepository(session).get(run.id)
    assert recovered.state is LabRunState.COMPLETED
    assert recovered.recovery_status is RecoveryStatus.SUCCEEDED
    assert runtime.recover_calls == 1


@pytest.mark.asyncio
async def test_worker_failure_after_fault_always_recovers(factory) -> None:
    runtime = FakeRuntime()
    run = make_run()
    run.state = LabRunState.OBSERVING
    run.fault_injected = True
    run.runtime_run_id = "runtime-1"
    async with factory() as session:
        await LabRunRepository(session).create(run)
    worker = LabRunWorker(factory, runtime)

    await worker.fail_run(run.id, "ALERT_TIMEOUT", timed_out=True)
    await worker.process(run.id)

    async with factory() as session:
        failed = await LabRunRepository(session).get(run.id)
    assert failed.state is LabRunState.TIMED_OUT
    assert failed.recovery_status is RecoveryStatus.SUCCEEDED
    assert runtime.recover_calls == 1


@pytest.mark.asyncio
async def test_worker_persists_the_specific_runtime_failure_code(factory) -> None:
    run = make_run()
    async with factory() as session:
        await LabRunRepository(session).create(run)

    await LabRunWorker(factory, UnreachableRuntime()).process(run.id)

    async with factory() as session:
        failed = await LabRunRepository(session).get(run.id)
    assert failed is not None
    assert failed.state is LabRunState.FAILED
    assert failed.failure_code == "RUNTIME_UNREACHABLE"


@pytest.mark.asyncio
async def test_worker_waits_until_target_ready(factory) -> None:
    runtime = FakeRuntime()
    runtime.target_state = "DEGRADED"
    run = make_run()
    async with factory() as session:
        await LabRunRepository(session).create(run)
    worker = LabRunWorker(factory, runtime)

    processed = await worker.process(run.id)
    assert processed.state is LabRunState.WAITING_FOR_TARGET
    assert runtime.start_calls == []


@pytest.mark.asyncio
async def test_timeout_after_attempted_mutation_recovers(factory) -> None:
    runtime = FakeRuntime()
    runtime.receipt = {"phase": "INJECTING_FAULT", "mutation_attempted": True}
    run = make_run()
    run.state = LabRunState.INJECTING_FAULT
    async with factory() as session:
        await LabRunRepository(session).create(run)
    worker = LabRunWorker(factory, runtime)

    processed = await worker.process(run.id)
    assert processed.state is LabRunState.RECOVERING
    assert processed.mutation_attempted is True
