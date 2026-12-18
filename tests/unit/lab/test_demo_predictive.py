from datetime import datetime, timezone
import pytest
from unittest.mock import AsyncMock, MagicMock

from k8s_incident_agent.lab.domain import PredictionEvidence, PredictionRef
from k8s_incident_agent.lab.models import LabRun, LabRunState, RecoveryStatus
from k8s_incident_agent.lab.predictive import collect_prediction_evidence, is_early_prediction


def test_forecast_is_early_only_before_actual_limit():
    # Direction: above (e.g. temperature rising towards 65.0)
    assert is_early_prediction(observed=54.0, limit=65.0, direction="above", eta_seconds=240.0)
    assert not is_early_prediction(observed=66.0, limit=65.0, direction="above", eta_seconds=0.0)
    assert not is_early_prediction(observed=65.0, limit=65.0, direction="above", eta_seconds=10.0)
    assert not is_early_prediction(observed=54.0, limit=65.0, direction="above", eta_seconds=None)
    assert not is_early_prediction(observed=None, limit=65.0, direction="above", eta_seconds=240.0)
    assert not is_early_prediction(observed=54.0, limit=65.0, direction="above", eta_seconds=-10.0)

    # Direction: below (e.g. UPS battery discharging towards 0.0)
    assert is_early_prediction(observed=0.3, limit=0.0, direction="below", eta_seconds=360.0)
    assert not is_early_prediction(observed=0.0, limit=0.0, direction="below", eta_seconds=10.0)
    assert not is_early_prediction(observed=-0.05, limit=0.0, direction="below", eta_seconds=10.0)
    assert not is_early_prediction(observed=0.3, limit=0.0, direction="below", eta_seconds=0.0)


def test_prediction_ref_and_evidence_schema():
    ref = PredictionRef(
        monitor_id="cabinet-thermal-forecast",
        algorithm="robust_linear",
        limit=65.0,
        horizon_seconds=1800,
    )
    assert ref.monitor_id == "cabinet-thermal-forecast"
    assert ref.algorithm == "robust_linear"
    assert ref.limit == 65.0
    assert ref.horizon_seconds == 1800

    now = datetime.now(timezone.utc)
    evidence = PredictionEvidence(
        algorithm="robust_linear",
        monitor_id="cabinet-thermal-forecast",
        config_version="v1",
        model_version="2026.10",
        entity_id="CB-01",
        evaluated_at=now,
        data_status="READY",
        observed=54.2,
        limit=65.0,
        slope_per_second=0.0333,
        central_eta_seconds=324.0,
        bound_eta_seconds=240.0,
        prediction_at_horizon=68.5,
        prediction_lower=66.0,
        prediction_upper=71.0,
        hindcast_origin_count=24,
        hindcast_error_q90=1.25,
        evidence_ref="state-1:snap-42",
    )
    dumped = evidence.model_dump(mode="json")
    assert dumped["algorithm"] == "robust_linear"
    assert dumped["entity_id"] == "CB-01"
    assert dumped["bound_eta_seconds"] == 240.0
    assert dumped["hindcast_origin_count"] == 24


@pytest.mark.asyncio
async def test_collect_p01_evidence_from_smart_snapshot():
    now = datetime.now(timezone.utc)
    mock_snapshot = MagicMock()
    mock_snapshot.evaluated_at = now.timestamp()
    mock_snapshot.sequence = 12
    mock_snapshot.result = {
        "data_status": "READY",
        "details": {
            "observed": 52.5,
            "limit": 65.0,
            "slope": 0.02,
            "central_eta_seconds": 625.0,
            "bound_eta_seconds": 500.0,
            "prediction_at_horizon": 66.5,
            "prediction_lower": 64.0,
            "prediction_upper": 69.0,
            "hindcast_origin_count": 22,
            "hindcast_error_q90": 0.9,
            "quality_reason": None,
        },
    }

    mock_state = MagicMock()
    mock_state.id = "state-cb01"
    mock_state.monitor_id = "cabinet-thermal-forecast"
    mock_state.config_version = "v1"
    mock_state.model_version = "model-2026"
    mock_state.entity_id = "CB-01"

    state = {
        "_id": mock_state.id, "monitor_id": mock_state.monitor_id,
        "config_version": mock_state.config_version, "model_version": mock_state.model_version,
        "entity_id": mock_state.entity_id,
    }
    snapshot = {"evaluated_at": now, "sequence": 12, "result": mock_snapshot.result}

    class Cursor:
        def sort(self, *args):
            return self

        def __aiter__(self):
            async def rows():
                yield snapshot
            return rows()

    collection = MagicMock()
    collection.find_one = AsyncMock(return_value=state)
    collection.find.return_value = Cursor()
    session = MagicMock()
    session.__getitem__.return_value = collection

    run = LabRun(
        id="run-p01",
        suite_id="iot-demo",
        scenario_id="thermal_forecast_prevention",
        problem_id="prob-p01",
        target_id="CB-01",
        application_id="",
        namespace="",
        telemetry_source="vietops-local",
        environment="development",
        execution_mode="telemetry",
        state=LabRunState.OBSERVING,
        recovery_status=RecoveryStatus.PENDING,
        fault_started_at=now,
    )

    evidence = await collect_prediction_evidence(run, session, now=now)
    assert evidence is not None
    assert evidence.algorithm == "robust_linear"
    assert evidence.monitor_id == "cabinet-thermal-forecast"
    assert evidence.entity_id == "CB-01"
    assert evidence.observed == 52.5
    assert evidence.limit == 65.0
    assert evidence.bound_eta_seconds == 500.0
    assert evidence.prediction_lower == 64.0
    assert evidence.prediction_upper == 69.0
    assert evidence.hindcast_origin_count == 22
    assert evidence.evidence_ref == "state-cb01:12"


@pytest.mark.asyncio
async def test_collect_p02_evidence_without_fabricated_intervals():
    now = datetime.now(timezone.utc)
    session = AsyncMock()

    mock_prom = AsyncMock()
    # Simulate Prometheus range data showing battery discharging
    # t0: 0.35, t1: 0.30
    now_ts = now.timestamp()
    mock_prom.query_range.return_value = [
        {
            "values": [
                [now_ts - 60, "0.35"],
                [now_ts, "0.30"],
            ]
        }
    ]

    run = LabRun(
        id="run-p02",
        suite_id="iot-demo",
        scenario_id="ups_forecast_prevention",
        problem_id="prob-p02",
        target_id="CB-02",
        application_id="",
        namespace="",
        telemetry_source="its-devices",
        environment="development",
        execution_mode="telemetry",
        state=LabRunState.OBSERVING,
        recovery_status=RecoveryStatus.PENDING,
        fault_started_at=now,
    )

    evidence = await collect_prediction_evidence(
        run, session, prometheus_client=mock_prom, now=now
    )
    assert evidence is not None
    assert evidence.algorithm == "predict_linear"
    assert evidence.entity_id == "CB-02"
    assert evidence.limit == 0.0
    assert evidence.observed == pytest.approx(0.30, abs=0.01)
    assert evidence.slope_per_second < 0
    assert evidence.central_eta_seconds > 0
    # No fabricated intervals for predict_linear
    assert evidence.bound_eta_seconds is None
    assert evidence.prediction_lower is None
    assert evidence.prediction_upper is None
    assert evidence.hindcast_origin_count is None


@pytest.mark.asyncio
async def test_collect_evidence_preserves_already_captured_evidence():
    session = AsyncMock()
    existing_evidence = PredictionEvidence(
        algorithm="robust_linear",
        entity_id="CB-01",
        evaluated_at=datetime.now(timezone.utc),
        observed=58.0,
        limit=65.0,
    )
    run = LabRun(
        id="run-p01-preserved",
        suite_id="iot-demo",
        scenario_id="thermal_forecast_prevention",
        problem_id="prob-p01",
        target_id="CB-01",
        application_id="",
        namespace="",
        telemetry_source="vietops-local",
        environment="development",
        execution_mode="telemetry",
        state=LabRunState.RECOVERING,
        prediction_evidence=existing_evidence.model_dump(mode="json"),
    )

    result = await collect_prediction_evidence(run, session)
    assert result is not None
    assert result.observed == 58.0
    # Did not execute any new database queries
    session.execute.assert_not_called()
