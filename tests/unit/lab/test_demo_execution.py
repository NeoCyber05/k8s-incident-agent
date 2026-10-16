"""Regression checks across the shipped ITS demo catalog and runtime boundaries."""

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from aiops_its.its.simulator.scenarios import default_scenarios_path, load_scenarios
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.lab.domain import CheckResult
from aiops_its.lab.observations import observe_iot_run
from aiops_its.lab.readiness import check_iot_readiness, resolve_iot_target
from aiops_its.lab.runner import LabRunner, load_configured_lab_catalog
from aiops_its.lab.correlation import matches_run_alert
from aiops_its.alerts.domain import AlertRecord


ROOT = Path(__file__).resolve().parents[3]
ITS_IDS = (
    "power_ups_cascade", "uplink_isolation", "camera_stream_hang",
    "water_level_rise", "sensor_sample_stuck", "collector_gap",
    "thermal_forecast_prevention", "ups_forecast_prevention",
)


def scenario_for(scenario_id):
    return next(s for s in load_configured_lab_catalog().list_scenarios() if s.scenario_id == scenario_id)


def test_single_its_suite_contains_all_eight_scenarios():
    catalog = load_configured_lab_catalog()
    assert {s.suite_id for s in catalog.list_suites()} == {"aiopslab", "iot-demo"}
    assert {s.scenario_id for s in catalog.list_scenarios("iot-demo")} == set(ITS_IDS)
    assert next(s for s in catalog.list_suites() if s.suite_id == "iot-demo").name == "ITS Demo"


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario_id", ITS_IDS)
async def test_queued_iot_run_dispatches_to_the_declared_simulator_scenario(monkeypatch, scenario_id):
    captured = []

    class Repository:
        def __init__(self, session):
            pass

        async def create_or_get(self, run):
            captured.append(run)
            return run

    monkeypatch.setattr("aiops_its.lab.runner.LabRunRepository", Repository)
    topology = load_topology(default_topology_path())
    scenario = scenario_for(scenario_id)
    runner = LabRunner(application_catalog=object(), log_streamer=object(), topology_provider=lambda: topology)
    await runner.start(object(), scenario)
    run = captured[0]
    simulator_catalog = load_scenarios(default_scenarios_path())
    assert run.problem_id == scenario.simulator_scenario
    assert run.problem_id in simulator_catalog
    targets = {step.target for step in simulator_catalog[run.problem_id].steps if step.target}
    assert not targets or targets == {run.target_id}


@pytest.mark.parametrize("scenario_id", ("water_level_rise", "sensor_sample_stuck"))
def test_passive_sensor_is_a_valid_simulator_target(scenario_id):
    scenario = scenario_for(scenario_id)
    assert resolve_iot_target(scenario, load_topology(default_topology_path())) == scenario.target_ref.node_id


@pytest.mark.asyncio
async def test_collector_readiness_does_not_require_a_topology_node(monkeypatch):
    async def ready(*args, key=None, **kwargs):
        return CheckResult(key=key or "scrape", met=True, message="ready")

    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", ready)
    monkeypatch.setattr("aiops_its.lab.readiness._check_scrape_job", ready)
    result = await check_iot_readiness(scenario_for("collector_gap"), topology=load_topology(default_topology_path()))
    assert result.ready


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "target", "metric", "key"), (
    ("cabinet", "CB-01", 'its_cabinet_power_supply_ok{cabinet_id="CB-01"}', "cabinet_power_supply_ok"),
    ("uplink", "FIBER-NTS-01", 'its_uplink_up{uplink_id="FIBER-NTS-01"}', "uplink_up"),
))
@pytest.mark.parametrize("value", (1.0, None))
async def test_target_observation_uses_its_own_metric_and_preserves_missing(kind, target, metric, key, value):
    now = datetime.now(timezone.utc)

    class Prometheus:
        async def query(self, expression):
            if "last_poll" in expression:
                return [{"value": [now.timestamp(), str(now.timestamp())]}]
            assert expression == metric
            return [] if value is None else [{"value": [now.timestamp(), str(value)]}]

    snapshot = await observe_iot_run(
        SimpleNamespace(target_kind=kind, target_id=target), prometheus_client=Prometheus(), now=now,
    )
    assert snapshot.complete is (value is not None)
    assert snapshot.normal is (value == 1.0)
    assert snapshot.samples[-1].key == key
    assert snapshot.samples[-1].value == value


def test_demo_alert_names_match_the_actual_prometheus_rules():
    rule_docs = [yaml.safe_load((ROOT / "infra/local/prometheus" / name).read_text(encoding="utf-8"))
                 for name in ("its_rules.yml", "its_smart_rules.yml")]
    rules = {rule["alert"].replace("_", "").casefold() for doc in rule_docs for group in doc["groups"] for rule in group["rules"] if "alert" in rule}
    for scenario_id in ITS_IDS:
        assert {name.replace("_", "").casefold() for name in scenario_for(scenario_id).expected_alert_names} <= rules


def test_long_running_scenarios_have_enough_alert_budget():
    assert scenario_for("sensor_sample_stuck").alert_timeout_seconds >= 420
    assert scenario_for("thermal_forecast_prevention").alert_timeout_seconds >= 900


def test_demo_thermal_monitor_is_actionable_without_weakening_quality_gates():
    from aiops_its.detection.smart.config import load_monitors

    monitors = load_monitors(ROOT / "config/its_smart_monitors.yaml")
    monitor = next(m for m in monitors if m.monitor_id == "cabinet-thermal-forecast")
    assert monitor.mode == "alert"
    assert monitor.fit_window_seconds == 1200
    assert monitor.hindcast_min_coverage_ratio == 0.8
    assert monitor.persistence_evaluations == 3
    recovery_budget = monitor.fit_window_seconds + monitor.recovery_evaluations * monitor.evaluation_interval_seconds + 120
    assert scenario_for("thermal_forecast_prevention").recovery_timeout_seconds >= recovery_budget


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ("temperature", "monitor", "battery"))
async def test_predictive_readiness_fails_closed_when_inputs_are_missing(monkeypatch, missing):
    async def ready(*args, key=None, **kwargs):
        return CheckResult(key=key or "scrape", met=True, message="ready")

    class Prometheus:
        async def query(self, expression):
            if missing == "monitor" and "smart_monitor" in expression:
                return []
            if missing == "temperature" and "temperature" in expression:
                return []
            if missing == "battery" and "battery" in expression:
                return []
            value = datetime.now(timezone.utc).timestamp() if "timestamp" in expression else 1
            return [{"value": [value, str(value)]}]

    monkeypatch.setattr("aiops_its.lab.readiness._check_http_ready", ready)
    monkeypatch.setattr("aiops_its.lab.readiness._check_scrape_job", ready)
    scenario = scenario_for("ups_forecast_prevention" if missing == "battery" else "thermal_forecast_prevention")
    result = await check_iot_readiness(scenario, topology=load_topology(default_topology_path()), prometheus_client=Prometheus())
    assert not result.ready


@pytest.mark.parametrize(("kind", "target", "name", "expected", "labels"), (
    ("cabinet", "CB-01", "ITSCabinetPowerFailure", "its_cabinet_power_failure", {"cabinet_id": "CB-01"}),
    ("uplink", "FIBER-NTS-01", "ITSUplinkDown", "its_uplink_down", {"uplink_id": "FIBER-NTS-01"}),
    ("collector", None, "ITSCollectorDown", "its_collector_down", {"service": "its-collector", "job": "its-devices"}),
))
def test_actual_its_alerts_correlate_to_their_own_run(kind, target, name, expected, labels):
    from aiops_its.lab.models import LabRun

    run = LabRun.create(suite_id="iot-demo", scenario_id="test", problem_id="test", domain="iot",
                        runtime_kind="its_simulator", execution_mode="telemetry", telemetry_source="its-devices",
                        environment="development", target_kind=kind, target_id=target, expected_alert_names=[expected])
    run.fault_started_at = datetime.now(timezone.utc)
    alert = AlertRecord.raise_alert(fingerprint="test", alert_name=name, service="its-collector",
                                   environment="development", severity="critical", starts_at=run.fault_started_at,
                                   labels={"telemetry_source": "its-devices", **labels})
    assert matches_run_alert(run, alert)
    alert.labels["telemetry_source"] = "its-field-lab"
    assert not matches_run_alert(run, alert)


def test_lab_worker_uses_container_addresses_and_alerts_keep_source_provenance():
    compose = yaml.safe_load((ROOT / "infra/local/compose.yaml").read_text(encoding="utf-8"))
    env = compose["services"]["aiops-its-lab-worker"]["environment"]
    assert "PROMETHEUS_URL=http://prometheus:9090" in env
    assert any(item.startswith("ITS_SIMULATOR_TOKEN=") for item in env)
    prometheus = yaml.safe_load((ROOT / "infra/local/prometheus/prometheus.yml").read_text(encoding="utf-8"))
    relabels = prometheus["alerting"]["alert_relabel_configs"]
    assert any(rule["source_labels"] == ["job"] and rule["target_label"] == "telemetry_source" for rule in relabels)


@pytest.mark.asyncio
@pytest.mark.parametrize(("scenario_id", "abnormal_metric", "abnormal_value"), (
    ("thermal_forecast_prevention", "its_cabinet_temperature_celsius", 67),
    ("water_level_rise", 'its_device_metric{device_id="WATER_LEVEL-01",metric="water_level_m"}', 0.8),
    ("sensor_sample_stuck", 'its_device_metric{device_id="TEMPERATURE_HUMIDITY-01",metric="data_age_seconds"}', 350),
))
async def test_recovery_requires_the_faulted_measurement_to_be_normal(scenario_id, abnormal_metric, abnormal_value):
    now = datetime.now(timezone.utc)
    topology = load_topology(default_topology_path())
    scenario = scenario_for(scenario_id)
    run = SimpleNamespace(target_kind=scenario.target_ref.kind, target_id=scenario.target_ref.node_id)

    class Prometheus:
        async def query(self, expression):
            if "last_poll" in expression:
                value = now.timestamp()
            elif abnormal_metric in expression:
                value = abnormal_value
            else:
                value = 1
            return [{"value": [now.timestamp(), str(value)]}]

    snapshot = await observe_iot_run(run, prometheus_client=Prometheus(), now=now, topology=topology)
    assert snapshot.complete
    assert not snapshot.normal


def test_shipped_thermal_profile_predicts_before_breach_with_persistence():
    from aiops_its.detection.smart.config import load_monitors
    from aiops_its.detection.smart.forecast import evaluate_forecast
    from aiops_its.detection.smart.models import EvaluationContext, Sample, Series, SeriesKey
    from aiops_its.its.simulator.engine import FieldSimulator
    from aiops_its.its.simulator.scenarios import ScenarioRunner

    spec = next(m for m in load_monitors(ROOT / "config/its_smart_monitors.yaml") if m.monitor_id == "cabinet-thermal-forecast")
    simulator = FieldSimulator(load_topology(default_topology_path()), seed=117)
    runner = ScenarioRunner(simulator, load_scenarios(default_scenarios_path()))
    key = SeriesKey(spec.source_id, spec.segment, spec.environment, spec.application_id, spec.expression, "CB-01")
    samples = []
    for minute in range(90):
        simulator.advance(60)
        reading = next(c for c in simulator.snapshot().cabinets if c.cabinet_id == "CB-01")
        samples.append(Sample(1_700_000_040 + minute * 60, reading.temperature_celsius))
    runner.start("thermal_forecast")
    streak = 0
    for minute in range(1, 16):
        simulator.advance(60)
        reading = next(c for c in simulator.snapshot().cabinets if c.cabinet_id == "CB-01")
        timestamp = samples[-1].timestamp + 60
        samples.append(Sample(timestamp, reading.temperature_celsius))
        result = evaluate_forecast(spec, Series(key, tuple(samples), "celsius", timestamp),
                                   EvaluationContext(timestamp, timestamp - 300))
        streak = streak + 1 if result.anomalous else 0
        if streak >= spec.persistence_evaluations:
            assert reading.temperature_celsius < spec.limit
            assert result.details["hindcast_origin_count"] >= 20
            assert result.details["central_eta_seconds"] > 0
            return
    pytest.fail("Thermal demo never completed prediction persistence before the physical breach")


@pytest.mark.asyncio
async def test_prediction_evidence_keeps_updating_until_alert_detection(monkeypatch):
    from aiops_its.lab.models import LabRun, LabRunState
    from aiops_its.lab.domain import PredictionEvidence
    from aiops_its.lab.predictive import collect_prediction_evidence

    now = datetime.now(timezone.utc)
    old = PredictionEvidence(algorithm="robust_linear", entity_id="CB-01", evaluated_at=now, observed=34.0, limit=65.0)
    new = old.model_copy(update={"observed": 52.0, "central_eta_seconds": 390.0})

    async def latest(run, session):
        return new

    monkeypatch.setattr("aiops_its.lab.predictive._collect_p01_evidence", latest)
    run = LabRun.create(suite_id="iot-demo", scenario_id="thermal_forecast_prevention", problem_id="thermal_forecast",
                        domain="iot", runtime_kind="its_simulator", execution_mode="telemetry", telemetry_source="its-devices",
                        environment="development", target_kind="cabinet", target_id="CB-01")
    run.state = LabRunState.OBSERVING
    run.prediction_evidence = old.model_dump(mode="json")
    assert (await collect_prediction_evidence(run, object())).observed == 52.0


def test_power_cascade_uses_reactive_timeline():
    from aiops_its.lab.progress import is_predictive_run

    scenario = scenario_for("power_ups_cascade")
    assert not is_predictive_run(SimpleNamespace(suite_id=scenario.suite_id, scenario_id=scenario.scenario_id,
                                               expected_alert_names=scenario.expected_alert_names, prediction_evidence=None))


@pytest.mark.asyncio
async def test_queued_predictive_run_from_before_the_merge_can_still_start():
    from unittest.mock import AsyncMock
    from aiops_its.lab.drivers import IotRuntimeDriver

    catalog = load_configured_lab_catalog()
    scenario = catalog.get_scenario("predictive-demo", "ups_forecast_prevention")
    client = SimpleNamespace(start=AsyncMock())
    run = SimpleNamespace(id="existing-run", suite_id="predictive-demo", scenario_id=scenario.scenario_id,
                          problem_id=scenario.public_metadata.problem_id, target_id="CB-02")
    await IotRuntimeDriver(iot_client=client).start(run)
    client.start.assert_awaited_once_with(run.id, "ups_drain", "CB-02", 900)
