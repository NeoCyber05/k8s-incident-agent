
import pytest

from aiops_its.benchmarks.its.metrics import system_summary
from aiops_its.benchmarks.its.models import AIOPS, BenchmarkCase, ExpectedRoot, FiredAlert, RunResult, SystemVerdict
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.mark.parametrize('node,name', [('other', 'Expected'), ('root', 'Wrong')])
def test_unrelated_notification_is_a_missed_fault_and_false_alarm(node, name):
    case = BenchmarkCase('c', 'c', 'named', 'device', 'easy', (), roots=(ExpectedRoot('root', frozenset({'Expected'}), 's'),))
    alert = FiredAlert('a', name, {}, node, 's', 0, 30)
    verdict = SystemVerdict(AIOPS, 1, (node,), 1, 0, {'s': (node,)}, 30)
    run = RunResult(case, 'live', 0, alerts=[alert], verdicts={AIOPS: verdict})
    summary = system_summary([run], AIOPS)
    assert summary['detection']['tp'] == 0
    assert summary['detection']['fn'] == 1
    assert summary['detection']['fp'] == 1
    assert summary['event_detection']['recall'] == 1


def test_two_roots_require_two_matching_observations():
    case = BenchmarkCase('c', 'c', 'named', 'device', 'hard', (), roots=(
        ExpectedRoot('r1', frozenset({'Expected'}), 's'), ExpectedRoot('r2', frozenset({'Expected'}), 's'),
    ))
    alert = FiredAlert('a', 'Expected', {}, 'r1', 's', 0, 30)
    verdict = SystemVerdict(AIOPS, 1, ('r1',), 1, 0, {'s': ('r1',)}, 30)
    summary = system_summary([RunResult(case, 'live', 0, alerts=[alert], verdicts={AIOPS: verdict})], AIOPS)
    assert summary['detection']['recall'] == 0.5


@pytest.fixture(scope='module')
def topology():
    return load_topology(default_topology_path(), profile='small')


def test_noisy_profile_can_cross_a_threshold_without_fabricating_reference_error(topology):
    node = next(n for n in topology.devices() if n.device_type == 'water_level')
    simulator = FieldSimulator(topology, seed=23)
    simulator.metric_profile(node.id, 'water_level_m', mode='noisy', base_value=2.0, amplitude=0.2, noise_std=0.03, period_seconds=40)
    values = []
    for _ in range(12):
        simulator.advance(5)
        reading = next(d for d in simulator.snapshot().devices if d.device_id == node.id)
        values.append(reading.metrics['water_level_m'])
        assert reading.metrics['reference_error_pct'] < 10
        assert reading.metrics['data_age_seconds'] < 120
    assert min(values) < 2 < max(values)
    with pytest.raises(SimulatorError, match='finite|nonnegative'):
        simulator.metric_profile(node.id, 'water_level_m', mode='noisy', amplitude=-1)


def test_suppressed_metric_cannot_substantiate_a_notification_for_another_metric(topology):
    from aiops_its.benchmarks.its.systems import AiopsTopologySystem
    from aiops_its.its.inhibition import load_inhibition_rules, default_inhibition_rules_path
    node = next(n for n in topology.devices() if n.device_type == 'water_level')
    alerts = [FiredAlert('wrong', 'ITSDeviceMetricCritical', {'metric': 'other'}, node.id, node.site_id, 0, 30),
              FiredAlert('suppressed', 'ITSDeviceMetricCritical', {'metric': 'water_level_m'}, node.id, node.site_id, 35, 65)]
    verdict = AiopsTopologySystem(topology, load_inhibition_rules(default_inhibition_rules_path())).evaluate(alerts)
    assert verdict.notifications == 1
    assert verdict.notified_alert_ids == ('wrong',)
    case = BenchmarkCase('c', 'c', 'named', 'metric', 'medium', (), roots=(
        ExpectedRoot(node.id, frozenset({'ITSDeviceMetricCritical'}), node.site_id, metric='water_level_m'),
    ))
    summary = system_summary([RunResult(case, 'live', 0, alerts=alerts, verdicts={AIOPS: verdict})], AIOPS)
    assert summary['detection']['tp'] == 0
    assert summary['detection']['fn'] == 1
    assert summary['detection']['fp'] == 1


def test_notified_matching_metric_substantiates_detection(topology):
    from aiops_its.benchmarks.its.systems import AiopsTopologySystem
    from aiops_its.its.inhibition import load_inhibition_rules, default_inhibition_rules_path

    node = next(n for n in topology.devices() if n.device_type == 'water_level')
    alerts = [FiredAlert('matching', 'ITSDeviceMetricCritical', {'metric': 'water_level_m'}, node.id, node.site_id, 0, 30),
              FiredAlert('suppressed', 'ITSDeviceMetricCritical', {'metric': 'other'}, node.id, node.site_id, 35, 65)]
    verdict = AiopsTopologySystem(topology, load_inhibition_rules(default_inhibition_rules_path())).evaluate(alerts)
    assert verdict.notified_alert_ids == ('matching',)
    case = BenchmarkCase('c', 'c', 'named', 'metric', 'medium', (), roots=(
        ExpectedRoot(node.id, frozenset({'ITSDeviceMetricCritical'}), node.site_id, metric='water_level_m'),
    ))
    summary = system_summary([RunResult(case, 'live', 0, alerts=alerts, verdicts={AIOPS: verdict})], AIOPS)
    assert {key: summary['detection'][key] for key in ('tp', 'fn', 'fp')} == {'tp': 1, 'fn': 0, 'fp': 0}


def test_explicit_empty_notification_identity_cannot_borrow_raw_alerts():
    case = BenchmarkCase('c', 'c', 'named', 'device', 'easy', (), roots=(ExpectedRoot('root', frozenset({'Expected'}), 's'),))
    alert = FiredAlert('a', 'Expected', {}, 'root', 's', 0, 30)
    verdict = SystemVerdict(AIOPS, 1, ('root',), 1, 0, {'s': ('root',)}, 30, notified_alert_ids=())
    summary = system_summary([RunResult(case, 'live', 0, alerts=[alert], verdicts={AIOPS: verdict})], AIOPS)
    assert {key: summary['detection'][key] for key in ('tp', 'fn', 'fp')} == {'tp': 0, 'fn': 1, 'fp': 1}
