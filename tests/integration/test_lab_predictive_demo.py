from datetime import datetime, timezone
import pytest
from tests.mongo_seed import seed, flush
from aiops_its.platform_kernel.mongo import commit_unit

from aiops_its.alerts.domain import AlertRecord, AlertStatus
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.detection.smart.persistence import (
    SmartMonitorSnapshotModel,
    SmartMonitorStateModel,
)
from aiops_its.lab.domain import ObservationSnapshot, ObservedSample, RuntimeReceipt
from aiops_its.lab.models import LabRun, LabRunState, RecoveryStatus
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.worker import LabRunWorker


class FakePredictiveDriver:
    def __init__(self, observed_samples: list[ObservedSample] | None = None) -> None:
        self.observed_samples = observed_samples or [
            ObservedSample(
                key="temperature_celsius",
                value=42.0,
                source="prometheus:its-devices",
                normal=True,
            )
        ]
        self.start_calls = 0
        self.recover_calls = 0

    async def check_readiness(self, scenario):
        raise NotImplementedError

    async def verify_baseline(self, run: LabRun) -> ObservationSnapshot:
        return ObservationSnapshot(
            captured_at=datetime.now(timezone.utc),
            samples=tuple(self.observed_samples),
            complete=True,
            normal=True,
        )

    async def start(self, run: LabRun) -> RuntimeReceipt:
        self.start_calls += 1
        return RuntimeReceipt(
            run_id=run.id,
            generation="gen-1",
            phase="FAULT_ACTIVE",
            mutation_attempted=True,
            mutation_confirmed=True,
            recovery_confirmed=False,
            fault_started_at=datetime.now(timezone.utc),
        )

    async def status(self, run: LabRun) -> RuntimeReceipt:
        return RuntimeReceipt(
            run_id=run.id,
            generation="gen-1",
            phase="FAULT_ACTIVE",
            mutation_attempted=True,
            mutation_confirmed=True,
            recovery_confirmed=False,
        )

    async def recover(self, run: LabRun) -> RuntimeReceipt:
        self.recover_calls += 1
        return RuntimeReceipt(
            run_id=run.id,
            generation="gen-1",
            phase="RECOVERED",
            mutation_attempted=True,
            mutation_confirmed=True,
            recovery_confirmed=True,
            recovered_at=datetime.now(timezone.utc),
        )

    async def renew(self, run: LabRun) -> None:
        pass

    async def release(self, run: LabRun) -> None:
        pass


@pytest.fixture
async def async_session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory


@pytest.mark.asyncio
async def test_p01_thermal_forecast_prevention_flow(async_session_factory):
    driver = FakePredictiveDriver(
        observed_samples=[
            ObservedSample(
                key="temperature_celsius",
                value=54.0,
                source="prometheus:its-devices",
                normal=True,
            )
        ]
    )
    worker = LabRunWorker(
        session_factory=async_session_factory,
        driver_registry={"its_simulator": driver},
    )

    now = datetime.now(timezone.utc)
    # Insert smart monitor state and snapshot in DB
    async with async_session_factory() as session:
        state = SmartMonitorStateModel(
            id="state-cb01",
            source_id="vietops-local",
            segment="simulator",
            environment="pilot",
            application_id="its-traffic-network",
            monitor_id="cabinet-thermal-forecast",
            entity_id="CB-01",
            config_version="v1",
            model_version="2026.10",
        )
        await seed(session, state)
        await session.flush()

        snapshot = SmartMonitorSnapshotModel(
            id="snap-p01",
            state_id=state.id,
            sequence=1,
            kind="transition",
            phase="alarm",
            evaluated_at=now.timestamp() + 10.0,
            result={
                "data_status": "READY",
                "details": {
                    "observed": 54.0,
                    "limit": 65.0,
                    "slope": 0.0333,
                    "central_eta_seconds": 330.0,
                    "bound_eta_seconds": 240.0,
                    "prediction_at_horizon": 68.0,
                    "prediction_lower": 65.5,
                    "prediction_upper": 71.0,
                    "hindcast_origin_count": 24,
                    "hindcast_error_q90": 1.1,
                    "quality_reason": None,
                },
            },
        )
        await seed(session, snapshot)
        await flush(session)

        # Create LabRun
        run = LabRun(
            id="run-p01-test",
            suite_id="predictive-demo",
            scenario_id="thermal_forecast_prevention",
            problem_id="prob-p01",
            domain="iot",
            target_id="CB-01",
            application_id="",
            namespace="",
            telemetry_source="vietops-local",
            environment="development",
            execution_mode="telemetry",
            state=LabRunState.QUEUED,
            recovery_status=RecoveryStatus.PENDING,
            expected_alert_names=["ITSCabinetThermalForecastPredicted"],
            runtime_kind="its_simulator",
            created_at=now,
            updated_at=now,
            transitions=[{"state": "QUEUED", "at": now.isoformat()}],
        )
        await LabRunRepository(session).save(run)

    # 1. Advance through QUEUED -> ACQUIRING_LEASE -> VERIFYING_BASELINE
    run = await worker.process("run-p01-test")
    assert run.state is LabRunState.VERIFYING_BASELINE

    # 2. Advance baseline -> STARTING_EXPERIMENT_WORKLOAD -> INJECTING_FAULT -> OBSERVING
    run = await worker.process("run-p01-test")
    assert run.state is LabRunState.OBSERVING
    assert run.fault_injected is True

    # 3. Raise alert after fault start
    alert_time = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        alert = AlertRecordModel(
            id="alert-p01",
            fingerprint="fp-p01",
            alert_name="ITSCabinetThermalForecastPredicted",
            service="CB-01",
            environment="pilot",
            severity="warning",
            status=AlertStatus.FIRING.value,
            starts_at=alert_time,
            last_seen_at=alert_time,
            labels={
                "telemetry_source": "vietops-local",
                "cabinet_id": "CB-01",
            },
            annotations={},
            content_hash="hash-p01",
        )
        await seed(session, alert)
        await flush(session)

    # 3. OBSERVING: collects prediction evidence and correlates alert -> ALERT_DETECTED
    run = await worker.process("run-p01-test")
    assert run.state is LabRunState.ALERT_DETECTED
    assert run.prediction_evidence is not None
    assert run.prediction_evidence["algorithm"] == "robust_linear"
    assert run.prediction_evidence["observed"] == 54.0
    assert run.prediction_evidence["bound_eta_seconds"] == 240.0
    assert run.prediction_evidence["hindcast_origin_count"] == 24

    # Early intervention: actual threshold 65°C was NEVER breached!
    assert run.actual_limit_crossed_at is None

    # Check progress timeline includes predictive events
    progress_keys = [e["key"] for e in run.progress_events]
    assert "prediction_observed" in progress_keys
    assert "predictive_alert_received" in progress_keys


@pytest.mark.asyncio
async def test_p02_ups_forecast_prevention_flow(async_session_factory):
    driver = FakePredictiveDriver(
        observed_samples=[
            ObservedSample(
                key="ups_battery_ratio",
                value=0.30,
                source="prometheus:its-devices",
                normal=True,
            )
        ]
    )
    worker = LabRunWorker(
        session_factory=async_session_factory,
        driver_registry={"its_simulator": driver},
    )

    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        run = LabRun(
            id="run-p02-test",
            suite_id="predictive-demo",
            scenario_id="ups_forecast_prevention",
            problem_id="prob-p02",
            domain="iot",
            target_id="CB-02",
            application_id="",
            namespace="",
            telemetry_source="its-devices",
            environment="development",
            execution_mode="telemetry",
            state=LabRunState.QUEUED,
            recovery_status=RecoveryStatus.PENDING,
            expected_alert_names=["ITSCabinetUpsExhaustionPredicted"],
            runtime_kind="its_simulator",
            created_at=now,
            updated_at=now,
            transitions=[{"state": "QUEUED", "at": now.isoformat()}],
        )
        await LabRunRepository(session).save(run)

    # Advance through initialization
    run = await worker.process("run-p02-test")
    assert run.state is LabRunState.VERIFYING_BASELINE
    run = await worker.process("run-p02-test")
    assert run.state is LabRunState.OBSERVING

    # Raise predictive alert after fault start
    alert_time = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        alert = AlertRecordModel(
            id="alert-p02",
            fingerprint="fp-p02",
            alert_name="ITSCabinetUpsExhaustionPredicted",
            service="CB-02",
            environment="development",
            severity="warning",
            status=AlertStatus.FIRING.value,
            starts_at=alert_time,
            last_seen_at=alert_time,
            labels={
                "telemetry_source": "its-devices",
                "cabinet_id": "CB-02",
            },
            annotations={},
            content_hash="hash-p02",
        )
        await seed(session, alert)
        await flush(session)

    # Advance in OBSERVING: derives predict_linear evidence and correlates alert -> ALERT_DETECTED
    run = await worker.process("run-p02-test")
    assert run.state is LabRunState.ALERT_DETECTED
    assert run.prediction_evidence is not None
    assert run.prediction_evidence["algorithm"] == "predict_linear"
    assert run.prediction_evidence["observed"] == 0.30
    assert run.prediction_evidence["limit"] == 0.0
    # No fabricated confidence intervals or bound ETA
    assert run.prediction_evidence["bound_eta_seconds"] is None
    assert run.prediction_evidence["prediction_lower"] is None
    assert run.prediction_evidence["prediction_upper"] is None
    assert run.actual_limit_crossed_at is None
