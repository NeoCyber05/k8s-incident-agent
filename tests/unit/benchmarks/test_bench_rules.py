import pytest

from aiops_its.benchmarks.its.rules import (
    COMPLEX_RULE_MARKERS,
    COMPLEX_RULES,
    UNSUPPORTED_RULES,
    AlertRuleEvaluator,
    RuleMirrorError,
    build_condition,
    load_rule_specs,
    parse_duration,
)
from aiops_its.benchmarks.its.series import Sample, SeriesStore
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


@pytest.fixture(scope="module")
def specs():
    return load_rule_specs()


def test_parse_duration():
    assert parse_duration("15s") == 15
    assert parse_duration("2m") == 120
    assert parse_duration(None) == 0


def test_every_its_rule_is_mirrored(specs):
    """Contract with infra/local/prometheus/its_rules.yml: adding a rule there must fail here."""
    assert specs, "no ITS rules loaded"
    for name, spec in specs.items():
        assert name not in UNSUPPORTED_RULES or name not in COMPLEX_RULES
        build_condition(spec)  # raises RuleMirrorError when neither simple nor mirrored


def test_complex_rule_constants_match_yaml(specs):
    for name, markers in COMPLEX_RULE_MARKERS.items():
        expr = " ".join(specs[name].expr.split())
        for marker in markers:
            assert marker in expr, f"{name}: YAML expr no longer contains {marker!r}; update the mirror"


def test_unknown_complex_rule_is_rejected(specs):
    spec = specs["ITSCabinetPowerFailure"].__class__(name="ITSNew", expr="foo(bar) > 1", for_seconds=0, labels={})
    with pytest.raises(RuleMirrorError):
        build_condition(spec)


def _cabinet(value, t):
    return Sample("its_cabinet_power_supply_ok", {"cabinet_id": "CB-01", "site": "nga-tu-so"}, value)


def test_for_duration_pending_firing_and_resolve(specs, topology):
    evaluator = AlertRuleEvaluator({"ITSCabinetPowerFailure": specs["ITSCabinetPowerFailure"]}, topology)
    store = SeriesStore()
    fired_at = None
    for t in range(0, 30, 5):
        store.ingest(float(t), [_cabinet(0.0, t)])
        if evaluator.evaluate(store, float(t)):
            fired_at = t
    assert fired_at == 15  # for: 15s
    alert = evaluator.alerts()[0]
    assert alert.node_id == "CB-01" and alert.site == "nga-tu-so" and alert.active_at == 0
    assert alert.labels["service"] == "CB-01" and alert.labels["domain"] == "its"
    store.ingest(30.0, [_cabinet(1.0, 30)])
    evaluator.evaluate(store, 30.0)
    assert evaluator.alerts()[0].resolved_at == 30.0
    assert not evaluator.pending


def test_short_blip_never_fires(specs, topology):
    evaluator = AlertRuleEvaluator({"ITSCabinetPowerFailure": specs["ITSCabinetPowerFailure"]}, topology)
    store = SeriesStore()
    for t, value in ((0, 0.0), (5, 0.0), (10, 1.0), (15, 1.0)):
        store.ingest(float(t), [_cabinet(value, t)])
        evaluator.evaluate(store, float(t))
    assert evaluator.alerts() == []


def test_device_metric_critical_joins_thresholds(specs, topology):
    evaluator = AlertRuleEvaluator(
        {name: specs[name] for name in ("ITSDeviceMetricCritical", "ITSDeviceMetricWarning")}, topology
    )
    labels = {"device_id": "TSC-02", "device_type": "controller", "site": "kim-lien", "cabinet_id": "CB-04"}
    threshold = {**labels, "metric": "phase_faults", "label_vi": "Lỗi pha đèn", "unit": "", "direction": "above"}
    store = SeriesStore()
    for t in range(0, 35, 5):
        store.ingest(
            float(t),
            [
                Sample("its_device_metric", {**labels, "metric": "phase_faults"}, 4.0),
                Sample("its_device_metric_threshold", {**threshold, "level": "critical"}, 2.0),
                Sample("its_device_metric_threshold", {**threshold, "level": "warning"}, 0.0),
            ],
        )
        evaluator.evaluate(store, float(t))
    names = [alert.name for alert in evaluator.alerts()]
    assert names == ["ITSDeviceMetricCritical"]  # warning is suppressed by `unless` critical
    assert evaluator.alerts()[0].node_id == "TSC-02"


def test_collector_down_when_last_poll_is_stale(specs, topology):
    evaluator = AlertRuleEvaluator({"ITSCollectorDown": specs["ITSCollectorDown"]}, topology)
    store = SeriesStore()
    for t in range(0, 125, 5):
        store.ingest(float(t), [Sample("its_collector_last_poll_timestamp_seconds", {"source": "simulator"}, 0.0)])
        evaluator.evaluate(store, float(t))
    alert = evaluator.alerts()[0]
    assert alert.name == "ITSCollectorDown" and alert.node_id is None and alert.fired_at == 95.0  # >60s, then for 30s
