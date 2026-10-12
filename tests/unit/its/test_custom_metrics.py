from __future__ import annotations

import pytest
from prometheus_client import generate_latest

from aiops_its.its.collector.exporter import FieldMetricsCollector, build_registry
from aiops_its.its.readings import DeviceReading, FieldSnapshot
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.simulator.scenarios import ScenarioRunner, parse_scenarios
from tests.unit.its.catalog_doc import document, topology


def reading(snapshot, device_id):
    return next(item for item in snapshot.devices if item.device_id == device_id)


@pytest.fixture
def simulator():
    return FieldSimulator(topology(), seed=3)


def test_custom_metrics_follow_the_normal_range(simulator):
    vms = reading(simulator.snapshot(now=0), "VMS-1")
    assert 0 <= vms.metrics["pixel_fault_pct"] <= 2
    assert "brightness_pct" not in vms.metrics  # no sim range declared
    assert vms.poe_watts == pytest.approx(25, rel=0.1)
    assert reading(simulator.snapshot(now=0), "CAM-1").metrics == {}


def test_metric_fault_moves_value_into_fault_range_and_clear_restores(simulator):
    simulator.metric_fault("VMS-1", "pixel_fault_pct")
    assert 20 <= reading(simulator.snapshot(now=0), "VMS-1").metrics["pixel_fault_pct"] <= 40
    simulator.metric_fault("VMS-1", "pixel_fault_pct", mode="clear")
    assert reading(simulator.snapshot(now=0), "VMS-1").metrics["pixel_fault_pct"] <= 2


def test_recover_clears_metric_faults(simulator):
    simulator.metric_fault("VMS-1", "pixel_fault_pct")
    assert simulator.fault_summary()["devices"]["VMS-1"]["metric_faults"] == ["pixel_fault_pct"]
    simulator.recover()
    assert reading(simulator.snapshot(now=0), "VMS-1").metrics["pixel_fault_pct"] <= 2


@pytest.mark.parametrize(
    ("device", "metric", "mode"),
    [("VMS-1", "nope", "fault"), ("VMS-1", "brightness_pct", "fault"), ("CB-1", "pixel_fault_pct", "fault"), ("VMS-1", "pixel_fault_pct", "explode")],
)
def test_invalid_metric_fault_is_rejected(simulator, device, metric, mode):
    with pytest.raises(SimulatorError):
        simulator.metric_fault(device, metric, mode=mode)


def test_offline_device_reports_no_metrics(simulator):
    simulator.switch_fail("SW-1")
    vms = reading(simulator.snapshot(now=0), "VMS-1")
    assert vms.up is False
    assert vms.metrics == {}


def test_snapshot_round_trips_metrics(simulator):
    snapshot = simulator.snapshot(now=0)
    assert FieldSnapshot.from_dict(snapshot.to_dict()) == snapshot


def test_set_topology_keeps_surviving_state_and_adds_new_nodes(simulator):
    simulator.metric_fault("VMS-1", "pixel_fault_pct")
    simulator.device_fail("CAM-1", mode="hardware")
    doc = document()
    doc["devices"].pop("CAM-1")
    ports = doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"]
    ports.pop(1)
    ports[3] = "VMS-2"
    doc["devices"]["VMS-2"] = {"type": "vms"}

    simulator.set_topology(topology(doc))

    assert "CAM-1" not in simulator.state.devices
    assert simulator.state.devices["VMS-1"].metric_faults == {"pixel_fault_pct"}
    assert simulator.state.devices["VMS-2"].metric_faults == set()
    assert {item.device_id for item in simulator.snapshot(now=0).devices} == {"VMS-1", "VMS-2"}


def test_runner_survives_a_step_whose_target_was_removed(simulator):
    catalog = parse_scenarios(
        {"scenarios": {"later": {"steps": [{"at": 10, "action": "metric_fault", "target": "VMS-1", "params": {"metric": "pixel_fault_pct"}}]}}}
    )
    runner = ScenarioRunner(simulator, catalog)
    runner.start("later")
    doc = document()
    doc["devices"].pop("VMS-1")
    doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"].pop(2)
    simulator.set_topology(topology(doc))
    simulator.advance(11)

    assert runner.tick() == []
    assert "error" in runner.history[-1]


def exposition(collector) -> str:
    return generate_latest(build_registry(collector)).decode()


def test_exporter_publishes_custom_metric_series(simulator):
    collector = FieldMetricsCollector(simulator.topology, source_name="simulator")
    collector.update(simulator.snapshot(now=1_700_000_000))
    text = exposition(collector)
    assert 'its_device_metric{cabinet_id="CB-1",device_id="VMS-1",device_type="vms",metric="pixel_fault_pct",site="s1"}' in text


def test_exporter_publishes_thresholds_before_first_poll(simulator):
    text = exposition(FieldMetricsCollector(simulator.topology, source_name="simulator"))
    assert (
        'its_device_metric_threshold{device_id="VMS-1",device_type="vms",direction="above",label_vi="Điểm ảnh lỗi",'
        'level="critical",meaning="device_health",metric="pixel_fault_pct",site="s1",unit="%"} 15.0'
    ) in text
    assert 'direction="below",label_vi="Độ sáng",level="warning",meaning="device_health",metric="brightness_pct"' in text
    assert 'device_id="CAM-1"' not in text.split("its_device_metric_threshold", 1)[1].split("# HELP", 1)[0]


def test_exporter_ignores_metrics_missing_from_the_catalog(simulator):
    collector = FieldMetricsCollector(simulator.topology, source_name="simulator")
    snapshot = simulator.snapshot(now=1)
    bogus = DeviceReading(
        device_id="VMS-1", device_type="vms", site="s1", cabinet_id="CB-1", switch_id="SW-1", port="2", up=True,
        metrics={"bogus": 1.0},
    )
    collector.update(FieldSnapshot(taken_at=1, devices=(bogus,), cabinets=snapshot.cabinets))
    assert 'metric="bogus"' not in exposition(collector)


import httpx

from aiops_its.its.simulator.app import SimulatorRuntime
from aiops_its.its.simulator.inventory_sync import InventorySync


def snapshot_transport(state):
    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append(dict(request.url.params))
        if state.get("fail"):
            return httpx.Response(500)
        if request.url.params.get("since") == str(state["revision"]):
            return httpx.Response(304)
        return httpx.Response(200, json={"revision": state["revision"], "document": state["document"]})

    return httpx.MockTransport(handler)


async def test_inventory_sync_fetches_then_honours_304():
    state = {"revision": 4, "document": document(), "calls": []}
    sync = InventorySync("http://api", transport=snapshot_transport(state))

    first = await sync.fetch()
    assert first is not None and "VMS-1" in first
    assert sync.revision == 4
    assert await sync.fetch() is None
    assert state["calls"] == [{}, {"since": "4"}]


async def test_inventory_sync_failure_returns_none():
    sync = InventorySync("http://api", transport=snapshot_transport({"fail": True, "calls": [], "revision": 0}))
    assert await sync.fetch() is None
    assert sync.revision is None


async def test_runtime_applies_inventory_changes_on_interval(simulator):
    doc = document()
    doc["devices"]["VMS-2"] = {"type": "vms"}
    doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"][3] = "VMS-2"
    state = {"revision": 1, "document": doc, "calls": []}
    metrics = FieldMetricsCollector(simulator.topology, source_name="simulator")
    runtime = SimulatorRuntime(
        simulator,
        ScenarioRunner(simulator, {}),
        metrics,
        inventory=InventorySync("http://api", transport=snapshot_transport(state)),
        inventory_interval_seconds=10,
    )

    await runtime.step(5)
    assert "VMS-2" not in simulator.topology
    await runtime.step(6)
    assert "VMS-2" in simulator.topology
    assert metrics.topology is simulator.topology


from aiops_its.its.health import FieldTrends, score_node
from aiops_its.its.live import LiveFieldState, device_metric_key, query_live_state


def live(**metrics):
    metrics = {"pixel_fault_pct": 1, "brightness_pct": 80, **metrics}
    samples = {"its_device_up": 1, **{device_metric_key(key): value for key, value in metrics.items()}}
    return LiveFieldState({"VMS-1": samples})


@pytest.mark.parametrize(
    ("metrics", "health", "reason"),
    [
        ({"pixel_fault_pct": 1}, "online", None),
        ({"pixel_fault_pct": 8}, "online", "Cảnh báo: Điểm ảnh lỗi 8% (ngưỡng 5%)"),
        ({"pixel_fault_pct": 18.25}, "degraded", "Điểm ảnh lỗi 18.25% (ngưỡng 15%)"),
        ({"brightness_pct": 10}, "degraded", "Độ sáng 10% (ngưỡng 20%)"),
    ],
)
def test_health_judges_catalog_metrics(metrics, health, reason):
    level, reasons = live(**metrics).health(topology(), "VMS-1")
    assert level == health
    assert (reason in reasons) if reason else reasons == []


def test_describe_lists_catalog_metrics():
    assert "pixel_fault_pct=18%" in live(pixel_fault_pct=18).describe(topology(), "VMS-1")


@pytest.mark.parametrize(("value", "score"), [(3, 100.0), (10, 50.0), (18, 0.0)])
def test_score_has_one_component_per_metric(value, score):
    result = score_node(topology(), live(pixel_fault_pct=value), FieldTrends({}), "VMS-1")
    component = next(item for item in result.components if item.key == "metric:pixel_fault_pct")
    assert component.score == score
    assert component.label == "Điểm ảnh lỗi"


async def test_live_query_keys_custom_samples_by_metric_label():
    body = {
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [
                {"metric": {"__name__": "its_device_metric", "device_id": "VMS-1", "metric": "pixel_fault_pct"}, "value": [1, "18"]},
                {"metric": {"__name__": "its_device_up", "device_id": "VMS-1"}, "value": [1, "1"]},
            ]
        }
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    state = await query_live_state("http://prom", transport=transport)
    assert state.value("VMS-1", device_metric_key("pixel_fault_pct")) == 18


from aiops_its.actions.domain import TargetRef
from aiops_its.actions.executors.base import ExecutorRejected, ExecutorRequest
from aiops_its.actions.executors.its import ItsFieldActionExecutor, target_kind_for
from aiops_its.agent.tools.its import ProposeItsPoeResetTool


class RecordingClient:
    def __init__(self):
        self.calls = []

    async def device_action(self, device_id, action, *, site_source="simulator"):
        self.calls.append((device_id, action))
        return {"device_id": device_id, "action": action, "recovered": True}


def device_request(action, device="VMS-1", kind="FieldDevice"):
    return ExecutorRequest(
        action_name=action,
        target=TargetRef(cluster="its-field", namespace="s1", resource_kind=kind, resource_name=device),
        arguments={"device_id": device},
    )


def test_new_device_types_use_the_generic_resource_kind():
    topo = topology()
    assert target_kind_for(topo.node("CAM-1")) == "Camera"
    assert target_kind_for(topo.node("VMS-1")) == "FieldDevice"


async def test_executor_runs_allowed_action_and_rejects_others():
    client = RecordingClient()
    executor = ItsFieldActionExecutor(client, topology())
    await executor.execute(device_request("its_reboot_device"))
    assert client.calls == [("VMS-1", "reboot_device")]
    with pytest.raises(ExecutorRejected, match="not allowed for device type vms"):
        await executor.execute(device_request("its_reset_poe_port"))


async def test_proposal_refuses_action_not_allowed_for_type():
    tool = ProposeItsPoeResetTool(action_service=None, topology=topology())
    result = await tool.safe_execute(device_id="VMS-1", reason="VMS frozen")
    assert result.error == "ActionNotAllowed"


from unittest.mock import AsyncMock

from aiops_its.agent.tools.its import QueryItsMetricHistoryTool
from aiops_its.rca.evidence import EvidenceItem
from aiops_its.telegram_chat.its_field import ItsFieldViews


def evidence_with(values):
    return EvidenceItem(
        id="ev", type="METRIC", query_template_id="its_device_metric", parameters={},
        time_range={"start": "a", "end": "b"}, checksum="c", redacted_excerpt="x",
        parsed=[{"labels": {}, "values": [{"timestamp": 1 + i, "value": v} for i, v in enumerate(values)]}],
    )


async def test_history_supports_catalog_metrics():
    prom = AsyncMock()
    prom.query = AsyncMock(return_value=[evidence_with([1.0, 9.0, 21.0])])
    result = await QueryItsMetricHistoryTool(topology=topology(), prom_client=prom).safe_execute(
        node_id="VMS-1", metric="custom:pixel_fault_pct", duration_minutes=30
    )
    assert result.status == "success"
    template_id, params, *_ = prom.query.await_args.args
    assert template_id == "its_device_metric"
    assert params == {"service": "VMS-1", "metric_key": "pixel_fault_pct"}
    assert "1 -> 21" in result.summary


async def test_history_rejects_metric_not_in_the_type_catalog():
    prom = AsyncMock()
    result = await QueryItsMetricHistoryTool(topology=topology(), prom_client=prom).safe_execute(
        node_id="CAM-1", metric="custom:pixel_fault_pct"
    )
    assert result.error == "MetricNotApplicable"
    prom.query.assert_not_awaited()


def test_telegram_row_uses_catalog_label():
    row = ItsFieldViews(None, topology=topology())._row(None, "VMS-1")
    assert row.label == "Biển báo điện tử VMS"


from aiops_its.its.topology import default_topology_path, load_topology


def test_repository_demo_inventory_shape():
    repo = load_topology(default_topology_path(), profile='small')
    assert len(repo.nodes("site")) == 6
    assert len(repo.devices()) == 94
    assert set(repo.device_types) == {
        "camera", "anpr_camera", "sensor", "controller", "vms", "weather_station", "speed_radar",
        "traffic_camera", "temperature_humidity", "water_level", "water_flow", "wind_sensor",
        "rain_gauge", "visibility_sensor", "air_quality", "light_sensor",
    }
    # Existing demo sites are untouched (tests and the Telegram demo rely on them).
    assert {"CAM-01", "CAM-02", "IOT-01"} <= set(repo.blast_radius("CB-01").devices)
    assert repo.blast_radius("CB-07").devices == ("ANPR-05", "CAM-13", "IOT-07", "RAD-04", "WX-03")
    assert {node.type_spec.code for node in repo.devices() if node.type_spec.metrics} >= {"vms", "weather_station"}
