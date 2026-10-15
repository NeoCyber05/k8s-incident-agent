from dataclasses import replace

import pytest

from aiops_its.benchmarks.its.catalog import load_benchmark_config, named_cases, select_cases
from aiops_its.benchmarks.its.metrics import system_summary
from aiops_its.benchmarks.its.models import AIOPS, AIOPS_LLM, BenchmarkCase, ExpectedRoot, FiredAlert, RunResult, SystemVerdict
from aiops_its.benchmarks.its.offline import OfflineDriver, SimRun
from aiops_its.benchmarks.its.rules import load_rule_specs
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.mark.parametrize('node,name', [('other', 'Expected'), ('root', 'Wrong')])
def test_unrelated_notification_is_a_missed_fault_and_false_alarm(node, name):
    case = BenchmarkCase('c', 'c', 'named', 'device', 'easy', (), roots=(ExpectedRoot('root', frozenset({'Expected'}), 's'),))
    alert = FiredAlert('a', name, {}, node, 's', 0, 30)
    verdict = SystemVerdict(AIOPS, 1, (node,), 1, 0, {'s': (node,)}, 30)
    run = RunResult(case, 'offline', 0, alerts=[alert], verdicts={AIOPS: verdict})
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
    summary = system_summary([RunResult(case, 'offline', 0, alerts=[alert], verdicts={AIOPS: verdict})], AIOPS)
    assert summary['detection']['recall'] == 0.5


@pytest.fixture(scope='module')
def topology():
    return load_topology(default_topology_path(), profile='small')


async def test_named_cases_also_capture_first_decision(topology):
    config = load_benchmark_config()
    case = next(c for c in named_cases(config, topology) if c.case_id == 'uplink_cut')
    # Only observations of the source are delayed; fault timing stays unchanged.
    from aiops_its.benchmarks.its.models import TelemetryGap
    case = replace(case, telemetry_gaps=(TelemetryGap(case.roots[0].node, 0, 180),), min_duration_s=300)
    run = await OfflineDriver(config, topology=topology).run_case(case)
    summary = system_summary([run], AIOPS)
    assert summary['top1']['value'] == 0
    assert summary['converged_top1']['value'] == 1


def test_stop_condition_does_not_wait_for_expected_root(topology):
    config = load_benchmark_config()
    case = BenchmarkCase('quiet', 'quiet', 'named', 'device', 'easy', (), roots=(ExpectedRoot('CAM-01', frozenset({'Impossible'}), 'nga-tu-so'),), horizon_s=300)
    driver = OfflineDriver(config, topology=topology)
    run = SimRun(case, topology, load_rule_specs(), step_seconds=5, warmup_seconds=30, seed=1)
    for _ in range(150):
        run.tick()
    assert driver._settled(run)


async def test_empty_llm_answer_is_not_replaced_by_correct_deterministic_ranking(topology):
    from aiops_its.benchmarks.its.models import LlmUsage

    class EmptyAnalyser:
        async def analyse(self, alert, store, topology):
            return (), LlmUsage('empty', calls=1)

    config = load_benchmark_config()
    case = next(c for c in named_cases(config, topology) if c.case_id == 'power_fail')
    run = await OfflineDriver(config, topology=topology, llm=EmptyAnalyser()).run_case(case)
    assert system_summary([run], AIOPS_LLM)['top1']['value'] == 0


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


def test_iot_has_threshold_challenges_and_competing_roots_in_same_site(topology):
    cases = select_cases(load_benchmark_config(), topology, 'iot').cases
    assert any(s.params.get('mode') == 'noisy' for c in cases for s in c.steps)
    assert any('/upstream_plus_independent_sensor/' in c.case_id and len({r.site for r in c.roots}) == 1 for c in cases)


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
    summary = system_summary([RunResult(case, 'offline', 0, alerts=alerts, verdicts={AIOPS: verdict})], AIOPS)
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
    summary = system_summary([RunResult(case, 'offline', 0, alerts=alerts, verdicts={AIOPS: verdict})], AIOPS)
    assert {key: summary['detection'][key] for key in ('tp', 'fn', 'fp')} == {'tp': 1, 'fn': 0, 'fp': 0}


def test_explicit_empty_notification_identity_cannot_borrow_raw_alerts():
    case = BenchmarkCase('c', 'c', 'named', 'device', 'easy', (), roots=(ExpectedRoot('root', frozenset({'Expected'}), 's'),))
    alert = FiredAlert('a', 'Expected', {}, 'root', 's', 0, 30)
    verdict = SystemVerdict(AIOPS, 1, ('root',), 1, 0, {'s': ('root',)}, 30, notified_alert_ids=())
    summary = system_summary([RunResult(case, 'offline', 0, alerts=[alert], verdicts={AIOPS: verdict})], AIOPS)
    assert {key: summary['detection'][key] for key in ('tp', 'fn', 'fp')} == {'tp': 0, 'fn': 1, 'fp': 1}


def test_frozen_first_decisions_skip_replay_but_capture_a_later_site(topology):
    from types import SimpleNamespace
    from aiops_its.benchmarks.its.systems import BaselineAlertmanager

    class CountingSystem(BaselineAlertmanager):
        calls = 0

        def evaluate(self, alerts):
            self.calls += 1
            return super().evaluate(alerts)

    driver = OfflineDriver(load_benchmark_config(), topology=topology)
    system = CountingSystem(topology)
    driver.systems_for = lambda _: [system]
    case = BenchmarkCase('c', 'c', 'named', 'device', 'easy', ())
    result = RunResult(case, 'offline', 0)
    run = SimpleNamespace(topology=topology, now=30)
    first = FiredAlert('a', 'Expected', {}, 'r1', 'first-site', 0, 0)
    driver._capture_initial_rankings(run, result, [first])
    assert result.initial_rankings[system.name] == {'first-site': ('r1',)}
    calls = system.calls
    run.now = 50
    driver._capture_initial_rankings(run, result, [first])
    assert system.calls == calls

    # A new independent site's arrival reopens observation; its own deadline
    # must pass, while evidence on the frozen site cannot rewrite that decision.
    later = FiredAlert('b', 'Expected', {}, 'r2', 'later-site', 60, 60)
    changed = FiredAlert('c', 'Expected', {}, 'r3', 'first-site', 70, 70)
    run.now = 80
    driver._capture_initial_rankings(run, result, [first, later, changed])
    assert 'later-site' not in result.initial_rankings[system.name]
    run.now = 90
    driver._capture_initial_rankings(run, result, [first, later, changed])
    assert result.initial_rankings[system.name] == {'first-site': ('r1',), 'later-site': ('r2',)}
    assert result.decision_at[system.name] == {'first-site': 30, 'later-site': 90}
    calls = system.calls
    run.now = 120
    driver._capture_initial_rankings(run, result, [first, later, changed])
    assert system.calls == calls


def test_empty_or_global_only_alert_stream_needs_no_localization_replay(topology):
    from types import SimpleNamespace
    from unittest.mock import Mock

    driver = OfflineDriver(load_benchmark_config(), topology=topology)
    system = Mock(name='system')
    system.name = 'test'
    system.evaluate.return_value = SystemVerdict('test', 0, (), 0, 0, {}, None)
    driver.systems_for = lambda _: [system]
    case = BenchmarkCase('c', 'c', 'named', 'platform', 'easy', ())
    result = RunResult(case, 'offline', 0)
    run = SimpleNamespace(topology=topology, now=100)
    driver._capture_initial_rankings(run, result, [])
    driver._capture_initial_rankings(run, result, [FiredAlert('global', 'ITSCollectorDown', {}, None, None, 0, 30)])
    system.evaluate.assert_not_called()
