from __future__ import annotations

import pytest

from aiops_its.its.live import LiveFieldState
from aiops_its.its.topology import default_topology_path, load_topology

import httpx

from aiops_its.its.live import query_live_state


def _series(count, *, timestamp=False):
    return [
        {"metric": {"__name__": "its_device_up", "device_id": f"D-{i}"},
         "value": [200, str(100 if timestamp else 1)]}
        for i in range(count)
    ]


@pytest.mark.asyncio
async def test_live_query_keeps_full_city_fleet_and_measurement_timestamps():
    def handler(request):
        timestamp = request.url.params["query"].startswith("timestamp(")
        return httpx.Response(200, json={"status": "success", "data": {
            "resultType": "vector", "result": _series(7000, timestamp=timestamp),
        }})

    live = await query_live_state("http://prom", transport=httpx.MockTransport(handler))
    assert len(live.samples) == 7000
    assert live.samples["D-6999"]["its_device_up"] == 1
    assert live.measurement_id("D-6999") == "its_device_up=100.000"
    assert live.is_fresh("D-6999", now=101, max_age=5)


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp_overflow", [False, True])
async def test_live_query_rejects_overflow_without_returning_partial_health(monkeypatch, timestamp_overflow):
    import aiops_its.its.live as module

    monkeypatch.setattr(module, "MAX_LIVE_SERIES", 10, raising=False)

    def handler(request):
        timestamp = request.url.params["query"].startswith("timestamp(")
        count = 11 if timestamp == timestamp_overflow else 2
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": _series(count)}})

    with pytest.raises(ValueError, match="series limit"):
        await query_live_state("http://prom", transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"status": "error", "error": "query failed"},
    {"status": "success", "data": {"result": {"unexpected": "shape"}}},
    {"status": "success", "data": {}},
    {"data": {"resultType": "vector", "result": []}},
    {"status": None, "data": {"resultType": "vector", "result": []}},
    {"status": "success", "data": {"result": []}},
    {"status": "success", "data": {"resultType": None, "result": []}},
])
async def test_live_query_rejects_failed_or_malformed_prometheus_response(payload):
    with pytest.raises(ValueError, match="Prometheus"):
        await query_live_state("http://prom", transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))


@pytest.mark.asyncio
async def test_city_trends_keep_tail_devices():
    from aiops_its.its.health import query_trends

    def handler(request):
        query = request.url.params["query"]
        label = "cabinet_id" if "cabinet" in query else "device_id"
        result = [{"metric": {label: f"D-{i}"}, "value": [200, "0.9"]} for i in range(7000)]
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})

    trends = await query_trends("http://prom", transport=httpx.MockTransport(handler))
    assert trends.value("D-6999", "availability") == 0.9


@pytest.mark.asyncio
async def test_timestamp_network_failure_keeps_values_without_claiming_freshness():
    def handler(request):
        if request.url.params["query"].startswith("timestamp("):
            raise httpx.ConnectError("timestamp unavailable", request=request)
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": _series(3)}})

    live = await query_live_state("http://prom", transport=httpx.MockTransport(handler))
    assert live.value("D-2", "its_device_up") == 1
    assert live.measurement_id("D-2") is None
    assert not live.is_fresh("D-2", now=201, max_age=5)


@pytest.mark.asyncio
async def test_live_query_discards_nonfinite_values_and_timestamps():
    payload = {"status": "success", "data": {"resultType": "vector", "result": [{
        "metric": {"__name__": "its_device_up", "device_id": "D-1"}, "value": [200, "NaN"],
    }]}}
    live = await query_live_state("http://prom", transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    assert live.samples == {}
    assert live.measurement_id("D-1") is None


@pytest.mark.asyncio
async def test_malformed_timestamp_json_is_not_a_network_fallback():
    def handler(request):
        if request.url.params["query"].startswith("timestamp("):
            return httpx.Response(200, content=b"invalid json")
        return httpx.Response(200, json={"status": "success", "data": {
            "resultType": "vector", "result": _series(2),
        }})

    with pytest.raises(ValueError):
        await query_live_state("http://prom", transport=httpx.MockTransport(handler))


@pytest.fixture
def topology():
    return load_topology(default_topology_path(), profile="small")


@pytest.mark.parametrize(
    "samples, node, expected, reason",
    [
        ({}, "CAM-01", "unknown", "Chưa có telemetry"),
        ({"CAM-01": {"its_device_up": 0}}, "CAM-01", "offline", "RTSP"),
        (
            {"CAM-01": {"its_device_up": 1, "its_camera_bitrate_kbps": 1800, "its_camera_bitrate_baseline_kbps": 4096}},
            "CAM-01",
            "degraded",
            "Bitrate còn 44%",
        ),
        ({"CAM-01": {"its_device_up": 1, "its_camera_frame_drop_ratio": 0.2}}, "CAM-01", "degraded", "Rớt khung hình"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 0, "its_cabinet_ups_battery_ratio": 0.4}}, "CB-01", "degraded", "UPS (40%)"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 0, "its_cabinet_ups_battery_ratio": 0}}, "CB-01", "offline", "UPS đã cạn"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_temperature_celsius": 58}}, "CB-01", "degraded", "Nhiệt độ cao"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_temperature_celsius": 67}}, "CB-01", "critical", "nguy hiểm"),
        ({"CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_fan_rpm": 0}}, "CB-01", "degraded", "Quạt"),
        ({"SW-01": {"its_switch_up": 0}}, "SW-01", "offline", "Switch"),
        ({"FIBER-NTS-01": {"its_uplink_up": 0}}, "FIBER-NTS-01", "offline", "Uplink"),
    ],
)
def test_health_classification(topology, samples, node, expected, reason):
    health, reasons = LiveFieldState(samples).health(topology, node)
    assert health == expected
    assert any(reason in item for item in reasons)


def test_healthy_nodes_have_no_reasons(topology):
    live = LiveFieldState(
        {
            "CAM-01": {"its_device_up": 1, "its_camera_bitrate_kbps": 4000, "its_camera_bitrate_baseline_kbps": 4096},
            "CB-01": {"its_cabinet_power_supply_ok": 1, "its_cabinet_temperature_celsius": 36, "its_cabinet_fan_rpm": 2400},
        }
    )
    assert live.health(topology, "CAM-01") == ("online", [])
    assert live.health(topology, "CB-01") == ("online", [])
