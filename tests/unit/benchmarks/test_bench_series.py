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
    return load_topology(default_topology_path())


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
