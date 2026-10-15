from collections import Counter
import json

import pytest

from aiops_its.benchmarks.its.catalog import load_benchmark_config, select_cases
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.live import LiveFieldState, device_metric_key


@pytest.fixture
def topology():
    return load_topology(default_topology_path(), profile='small')


def test_iot_suite_has_independent_cases_and_covers_device_families(topology):
    selection = select_cases(load_benchmark_config(), topology, 'iot')
    assert len(selection.cases) == 300
    assert selection.repeats == 1
    assert Counter(c.difficulty for c in selection.cases) == {'hard': 150, 'medium': 90, 'easy': 60}
    # Renaming a case or changing only its random seed must not inflate diversity.
    fingerprints = [json.dumps([(s.at, s.action, s.target, dict(s.params)) for s in c.steps], sort_keys=True) for c in selection.cases]
    assert len(set(fingerprints)) == 300
    covered = {topology.node(s.target).device_type for c in selection.cases for s in c.steps if s.target and topology.node(s.target).kind == 'device'}
    assert {'camera', 'traffic_camera', 'controller', 'vms', 'temperature_humidity', 'water_level', 'water_flow', 'wind_sensor', 'rain_gauge', 'visibility_sensor', 'air_quality', 'light_sensor'} <= covered
    controls = [c for c in selection.cases if c.expect_incidents == 0]
    assert len(controls) == 60
    assert any(c.observation_kind == 'environment' for c in selection.cases)


def test_iot_sampling_is_reproducible_and_rejects_small_topology(topology):
    config = load_benchmark_config()
    first = select_cases(config, topology, 'iot', seed=23)
    second = select_cases(config, topology, 'iot', seed=23)
    assert first.cases == second.cases
    from aiops_its.benchmarks.its.catalog import BenchmarkConfigError
    from tests.unit.its.catalog_doc import topology as small_topology
    with pytest.raises(BenchmarkConfigError, match='coverage|300|quota'):
        select_cases(config, small_topology(), 'iot')


def test_iot_hardware_cases_expect_camera_alert_for_traffic_camera(topology):
    selection = select_cases(load_benchmark_config(), topology, 'iot')
    traffic_cases = [
        case for case in selection.cases
        if '/hardware_unreachable/' in case.case_id
        and topology.node(case.steps[0].target).device_type == 'traffic_camera'
    ]
    assert traffic_cases
    assert all(case.roots[0].alerts == frozenset({'ITSCameraOffline'}) for case in traffic_cases)


def test_sensor_gap_never_fabricates_zero_and_recovery_is_fresh(topology):
    simulator = FieldSimulator(topology, seed=23)
    node = next(n for n in topology.devices() if n.device_type == 'water_level')
    simulator.metric_profile(node.id, 'water_level_m', mode='missing')
    simulator.advance(360)
    reading = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    assert reading.up
    assert 'water_level_m' not in reading.metrics
    assert reading.metrics['data_age_seconds'] >= 360
    assert LiveFieldState({node.id: {'its_device_up': 1, device_metric_key('data_age_seconds'): 360}}).health(topology, node.id)[0] == 'unknown'
    simulator.recover()
    reading = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    assert 'water_level_m' in reading.metrics
    assert reading.metrics['data_age_seconds'] < 120


def test_environment_breach_is_not_a_broken_sensor(topology):
    node = next(n for n in topology.devices() if n.device_type == 'water_level')
    live = LiveFieldState({node.id: {'its_device_up': 1, device_metric_key('water_level_m'): 2.5, device_metric_key('data_age_seconds'): 0, device_metric_key('reference_error_pct'): 0}})
    assert live.health(topology, node.id)[0] == 'online'
    metric = node.type_spec.metric('water_level_m')
    assert metric.level(2.5) == 'critical'
    assert metric.meaning == 'environment'


def test_drift_grows_with_elapsed_time_and_stuck_value_has_age(topology):
    simulator = FieldSimulator(topology, seed=23)
    node = next(n for n in topology.devices() if n.device_type == 'water_flow')
    simulator.metric_profile(node.id, 'velocity_mps', mode='drift', rate_per_second=0.002)
    simulator.advance(100)
    a = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    simulator.advance(200)
    b = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    assert b.metrics['velocity_mps'] > a.metrics['velocity_mps']
    simulator.metric_profile(node.id, 'velocity_mps', mode='stuck')
    a = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    simulator.advance(300)
    b = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    assert b.metrics['velocity_mps'] == a.metrics['velocity_mps']
    assert b.metrics['data_age_seconds'] >= 300


def test_flow_uses_the_commissioned_cross_section(topology):
    simulator = FieldSimulator(topology)
    node = next(n for n in topology.devices() if n.device_type == 'water_flow')
    reading = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    assert reading.metrics['flow_m3s'] == pytest.approx(reading.metrics['velocity_mps'] * 2.5, abs=0.02)


@pytest.mark.parametrize('mode', ['seasonal', 'stuck', 'drift'])
def test_flow_profiles_preserve_physical_coupling(topology, mode):
    simulator = FieldSimulator(topology)
    node = next(n for n in topology.devices() if n.device_type == 'water_flow')
    simulator.metric_profile(node.id, 'flow_m3s', mode=mode)
    simulator.advance(170)
    reading = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    assert reading.metrics['flow_m3s'] == pytest.approx(reading.metrics['velocity_mps'] * 2.5, abs=0.02)


def test_missing_light_measurement_is_unknown_even_with_healthy_diagnostics(topology):
    from aiops_its.its.health import FieldTrends, score_node
    simulator = FieldSimulator(topology)
    node = next(n for n in topology.devices() if n.device_type == 'light_sensor')
    simulator.metric_profile(node.id, 'illuminance_lux', mode='missing')
    reading = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
    live = LiveFieldState({node.id: {'its_device_up': 1, **{device_metric_key(k): v for k, v in reading.metrics.items()}}})
    assert live.health(topology, node.id)[0] == 'unknown'
    assert score_node(topology, live, FieldTrends({}), node.id).score is None


def test_confirmed_sensor_health_fault_can_be_localized_but_hazard_cannot(topology):
    node = next(n for n in topology.devices() if n.device_type == 'water_level')
    healthy = {device_metric_key(m.key): sum(m.sim_normal) / 2 for m in node.type_spec.metrics}
    healthy['its_device_up'] = 1
    healthy[device_metric_key('water_level_m')] = 0.9
    live = LiveFieldState({node.id: healthy})
    assert live.is_failing(topology, node.id) is None
    healthy[device_metric_key('data_age_seconds')] = 400
    live = LiveFieldState({node.id: healthy})
    assert live.is_failing(topology, node.id) is not None


def test_no_traffic_is_valid_and_congestion_is_not_broken_counter(topology):
    node = next(n for n in topology.devices() if n.device_type == 'sensor')
    values = {'its_device_up': 1, device_metric_key('vehicles_per_min'): 0,
              device_metric_key('occupancy_pct'): 99}
    live = LiveFieldState({node.id: values})
    assert live.health(topology, node.id)[0] == 'online'
    assert live.is_failing(topology, node.id) is None
    assert node.type_spec.metric('vehicles_per_min').level(0) == 'ok'
    assert node.type_spec.metric('occupancy_pct').meaning == 'environment'


def test_non_poe_equipment_cannot_be_recovered_by_poe_reset(topology):
    node = next(n for n in topology.devices() if n.device_type == 'vms')
    simulator = FieldSimulator(topology)
    assert node.type_spec.poe_watts == 0
    with pytest.raises(SimulatorError, match='PoE|allowed'):
        simulator.reset_poe_port(node.id)


def test_detection_scores_penalize_misses_and_false_alarms():
    from aiops_its.benchmarks.its.metrics import system_summary
    from aiops_its.benchmarks.its.models import AIOPS, BenchmarkCase, RunResult, SystemVerdict
    cases = [
        BenchmarkCase('hit', 'hit', 'generated', 'metric', 'medium', (), expect_alerts=frozenset({'ITSDeviceMetricCritical'})),
        BenchmarkCase('miss', 'miss', 'generated', 'metric', 'medium', (), expect_alerts=frozenset({'ITSDeviceMetricCritical'})),
        BenchmarkCase('false', 'false', 'generated', 'negative', 'easy', (), expect_incidents=0, observation_kind='normal'),
        BenchmarkCase('quiet', 'quiet', 'generated', 'negative', 'easy', (), expect_incidents=0, observation_kind='normal'),
    ]
    runs = []
    for case, notifications in zip(cases, [1, 0, 1, 0]):
        run = RunResult(case, 'offline', 0)
        run.verdicts[AIOPS] = SystemVerdict(AIOPS, notifications, (), notifications, 0, {}, 30 if notifications else None)
        runs.append(run)
    summary = system_summary(runs, AIOPS)
    assert summary['event_detection'] == {'tp': 1, 'fn': 1, 'fp': 1, 'tn': 1, 'precision': 0.5, 'recall': 0.5, 'f1': 0.5, 'false_positive_rate': 0.5}


@pytest.mark.asyncio
async def test_late_upstream_evidence_cannot_rewrite_first_decision(topology):
    from aiops_its.benchmarks.its.models import AIOPS
    from aiops_its.benchmarks.its.offline import OfflineDriver
    from aiops_its.benchmarks.its.metrics import system_summary
    selection = select_cases(load_benchmark_config(), topology, 'iot')
    case = next(c for c in selection.cases if c.case_id == 'iot/upstream_plus_independent_sensor/000')
    result = await OfflineDriver(load_benchmark_config(), topology=topology).run_case(case)
    upstream = case.roots[0]
    assert upstream.node in result.verdicts[AIOPS].ranking[upstream.site]
    assert upstream.node not in result.initial_rankings[AIOPS][upstream.site]
    summary = system_summary([result], AIOPS)
    assert summary['top3']['value'] < summary['converged_top3']['value']


def test_delayed_observation_is_absent_not_a_fresh_cached_value(topology):
    from aiops_its.benchmarks.its.offline import SimRun
    from aiops_its.benchmarks.its.rules import load_rule_specs
    selection = select_cases(load_benchmark_config(), topology, 'iot')
    case = next(c for c in selection.cases if c.case_id == 'iot/upstream_plus_independent_sensor/000')
    run = SimRun(case, topology, load_rule_specs(), step_seconds=15, warmup_seconds=30, seed=7)
    run.tick()
    run.tick()
    delayed = case.roots[0].node
    assert not any(s.labels.get('uplink_id') == delayed for s in run.store.instant('its_uplink_up'))
    assert run.simulator.state.uplinks_ok[delayed] is False


def test_initial_score_excludes_future_faults_and_llm_has_no_convergence():
    from aiops_its.benchmarks.its.models import AIOPS, AIOPS_LLM, BenchmarkCase, ExpectedRoot, RunResult, SystemVerdict
    from aiops_its.benchmarks.its.metrics import system_summary
    case = BenchmarkCase('iot/temporal', 'temporal', 'generated', 'timing', 'hard', (), roots=(
        ExpectedRoot('sensor', frozenset(), 's', 0), ExpectedRoot('cabinet', frozenset(), 's', 420),
    ))
    result = RunResult(case, 'offline', 0, fault_at=30)
    for system in (AIOPS, AIOPS_LLM):
        result.verdicts[system] = SystemVerdict(system, 2, ('sensor', 'cabinet'), 1, 0, {'s': ('sensor', 'cabinet')}, 180)
        result.initial_rankings[system] = {'s': ('sensor',)}
        result.decision_at[system] = {'s': 210}
        assert system_summary([result], system)['top1']['value'] == 1
    assert system_summary([result], AIOPS_LLM)['converged_top3']['value'] is None
