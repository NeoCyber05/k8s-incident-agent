import pytest

from aiops_its.benchmarks.its.series import (
    Sample,
    SeriesStore,
    collect_samples,
    deriv,
    predict_linear,
)
from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.live import query_live_state
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


def test_predict_linear_and_deriv_on_a_line():
    points = [(0.0, 10.0), (5.0, 11.0), (10.0, 12.0)]
    assert deriv(points) == pytest.approx(0.2)
    assert predict_linear(points, 100.0, now=10.0) == pytest.approx(32.0)
    assert predict_linear([(0.0, 1.0)], 10.0, now=0.0) is None


def test_store_keeps_window_and_current_samples():
    store = SeriesStore(retention_seconds=20)
    for t in (0, 5, 10, 15, 20, 25):
        store.ingest(float(t), [Sample("m", {"site": "a"}, float(t))])
    sample = store.instant("m")[0]
    assert sample.value == 25.0
    assert store.window(sample, 10) == [(20.0, 20.0), (25.0, 25.0)]
    assert store.window(sample, 100)[0][0] == 5.0  # retention dropped t=0


def test_collect_samples_uses_production_exporter(topology):
    simulator = FieldSimulator(topology, seed=1)
    collector = FieldMetricsCollector(topology, "simulator")
    collector.update(simulator.snapshot(now=0.0))
    samples = collect_samples(collector)
    names = {sample.name for sample in samples}
    assert {"its_device_up", "its_cabinet_power_supply_ok", "its_uplink_up", "its_device_metric_threshold"} <= names
    up = next(s for s in samples if s.name == "its_device_up" and s.labels["device_id"] == "CAM-01")
    assert up.labels["site"] == "nga-tu-so" and up.value == 1.0


def test_collected_samples_own_immutable_labels_and_reuse_canonical_keys():
    from types import SimpleNamespace

    labels = {'site': 'a', 'device_id': 'D-1'}
    raw = SimpleNamespace(name='its_device_up', labels=labels, value=1)
    collector = SimpleNamespace(collect=lambda: [SimpleNamespace(samples=[raw])])
    sample = collect_samples(collector)[0]
    first_key = sample.key
    labels['device_id'] = 'D-2'
    assert sample.labels == {'site': 'a', 'device_id': 'D-1'}
    assert sample.key == ('its_device_up', (('device_id', 'D-1'), ('site', 'a')))
    with pytest.raises(TypeError):
        sample.labels['device_id'] = 'D-3'
    assert sample.key is first_key


def test_manual_mutable_sample_key_tracks_labels_without_merging_history():
    labels = {'site': 'a', 'device_id': 'D-1'}
    sample = Sample('its_device_up', labels, 1)
    store = SeriesStore()
    store.ingest(0, [sample])
    first_key = sample.key
    labels['device_id'] = 'D-2'
    assert sample.key != first_key
    store.ingest(5, [sample])
    assert store.history('D-1') == {'its_device_up': [(0, 1)]}
    assert store.history('D-2') == {'its_device_up': [(5, 1)]}
    assert store.window(sample, 10) == [(5, 1)]


async def test_mock_transport_serves_query_live_state(topology):
    simulator = FieldSimulator(topology, seed=1)
    simulator.device_fail("CAM-02", mode="poe_hang")
    collector = FieldMetricsCollector(topology, "simulator")
    collector.update(simulator.snapshot(now=0.0))
    store = SeriesStore()
    store.ingest(0.0, collect_samples(collector))

    live = await query_live_state("http://bench", site_id="nga-tu-so", transport=store.transport())

    assert live.value("CAM-02", "its_device_up") == 0.0
    assert live.value("CAM-01", "its_device_up") == 1.0
    assert live.value("CAM-03", "its_device_up") is None  # other site filtered out


def test_non_selector_queries_return_empty():
    store = SeriesStore()
    store.ingest(0.0, [Sample("its_device_up", {"site": "a"}, 1.0)])
    assert store.prometheus_vector("deriv(its_device_up[5m])") == []


async def test_transport_preserves_measurement_identity_for_complete_fleet():
    store = SeriesStore()
    samples = [Sample("its_device_up", {"device_id": f"D-{i}", "site": "city"}, 1) for i in range(7000)]
    store.ingest(120.0, samples)
    first = await query_live_state("http://bench", transport=store.transport())
    assert first.measurement_id("D-6999") == "its_device_up=120.000"
    assert first.is_fresh("D-6999", now=121, max_age=5)
    same = await query_live_state("http://bench", transport=store.transport())
    assert same.measurement_id("D-6999") == first.measurement_id("D-6999")
    store.ingest(125.0, samples[:-1])
    later = await query_live_state("http://bench", transport=store.transport())
    assert later.measurement_id("D-0") == "its_device_up=125.000"
    assert later.value("D-6999", "its_device_up") is None
    assert later.measurement_id("D-6999") is None


def test_timestamp_query_uses_same_site_and_metric_filters():
    store = SeriesStore()
    store.ingest(50.0, [
        Sample("its_device_up", {"device_id": "D-1", "site": "a"}, 1),
        Sample("its_device_up", {"device_id": "D-2", "site": "b"}, 0),
        Sample("its_device_metric", {"device_id": "D-1", "site": "a"}, 30),
    ])
    rows = store.prometheus_vector('timestamp({__name__=~"its_device_up",site="a"})')
    assert len(rows) == 1
    assert rows[0]["metric"]["device_id"] == "D-1"
    assert float(rows[0]["value"][1]) == 50


def test_history_selects_series_by_node_and_metric():
    from aiops_its.benchmarks.its.series import Sample, SeriesStore

    store = SeriesStore()
    store.ingest(0, [
        Sample("its_device_up", {"device_id": "A"}, 1.0),
        Sample("its_device_metric", {"device_id": "A", "metric": "rain_mm"}, 2.0),
        Sample("its_device_metric_threshold", {"device_id": "A", "metric": "rain_mm"}, 50.0),
        Sample("its_device_info", {"device_id": "A"}, 1.0),
        Sample("its_device_up", {"device_id": "B"}, 0.0),
    ])
    store.ingest(5, [Sample("its_device_up", {"device_id": "A"}, 0.0)])
    assert store.history("A", "its_device_up") == {"its_device_up": [(0, 1.0), (5, 0.0)]}
    assert store.history("A", "rain_mm") == {"its_device_metric{metric=rain_mm}": [(0, 2.0)]}
    assert set(store.history("A")) == {"its_device_up", "its_device_metric{metric=rain_mm}"}
    assert store.history("missing") == {}
    assert store.history("A", "missing") == {}
