from __future__ import annotations

import json

import httpx
import pytest
from aiops_its.its.health import (
    FORECAST_HORIZON_S,
    FieldTrends,
    forecasts_for,
    format_eta,
    query_trends,
    score_node,
)
from aiops_its.its.live import LiveFieldState
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


HEALTHY = {
    "CAM-01": {
        "its_device_up": 1,
        "its_camera_bitrate_kbps": 4000,
        "its_camera_bitrate_baseline_kbps": 4096,
        "its_camera_frame_drop_ratio": 0.002,
    },
    "IOT-01": {"its_device_up": 1, "its_device_metric:vehicles_per_min": 20, "its_device_metric:occupancy_pct": 30},
    "CB-01": {
        "its_cabinet_power_supply_ok": 1,
        "its_cabinet_ups_battery_ratio": 1.0,
        "its_cabinet_temperature_celsius": 36,
        "its_cabinet_fan_rpm": 2400,
    },
    "SW-01": {"its_switch_up": 1},
}


def _live(**overrides):
    samples = {key: dict(value) for key, value in HEALTHY.items()}
    for node_id, metrics in overrides.items():
        samples.setdefault(node_id.replace("_", "-"), {}).update(metrics)
    return LiveFieldState(samples)


def test_healthy_nodes_score_high_without_forecasts(topology):
    live = _live()
    trends = FieldTrends({"CAM-01": {"availability": 1.0, "bitrate_slope": 0.0}, "CB-01": {"temperature_slope": 0.0}})
    for node_id in ("CAM-01", "IOT-01", "CB-01", "SW-01"):
        result = score_node(topology, live, trends, node_id)
        assert result.score is not None and result.score >= 95, (node_id, result)
        assert result.grade == "good"
        assert result.forecasts == ()


def test_unknown_node_has_no_score(topology):
    result = score_node(topology, LiveFieldState({}), FieldTrends({}), "CAM-01")
    assert result.score is None
    assert result.grade == "unknown"


def test_offline_device_scores_zero(topology):
    result = score_node(topology, _live(CAM_01={"its_device_up": 0}), FieldTrends({}), "CAM-01")
    assert result.score == 0
    assert result.grade == "poor"


def test_availability_history_lowers_score_of_flapping_device(topology):
    steady = score_node(topology, _live(), FieldTrends({"CAM-01": {"availability": 1.0}}), "CAM-01")
    flapping = score_node(topology, _live(), FieldTrends({"CAM-01": {"availability": 0.5}}), "CAM-01")
    assert flapping.score < steady.score - 15
    component = next(item for item in flapping.components if item.key == "availability")
    assert component.score == 50


def test_rising_cabinet_temperature_predicts_overheat(topology):
    # 48C rising 0.1C/s -> reaches the 65C critical limit in 170s.
    live = _live(CB_01={"its_cabinet_temperature_celsius": 48, "its_cabinet_fan_rpm": 0})
    trends = FieldTrends({"CB-01": {"temperature_slope": 0.1}})
    forecasts = forecasts_for(topology, live, trends, "CB-01")
    assert [item.kind for item in forecasts] == ["overheat"]
    assert forecasts[0].eta_seconds == pytest.approx(170)
    assert forecasts[0].threshold == 65
    assert "quá nhiệt" in forecasts[0].message

    result = score_node(topology, live, trends, "CB-01")
    trend = next(item for item in result.components if item.key == "trend")
    assert trend.score < 10
    assert result.grade in ("fair", "poor")


def test_temperature_noise_does_not_predict(topology):
    live = _live(CB_01={"its_cabinet_temperature_celsius": 36})
    trends = FieldTrends({"CB-01": {"temperature_slope": 0.001}})
    assert forecasts_for(topology, live, trends, "CB-01") == ()


def test_already_critical_temperature_is_not_a_forecast(topology):
    live = _live(CB_01={"its_cabinet_temperature_celsius": 67})
    trends = FieldTrends({"CB-01": {"temperature_slope": 0.1}})
    assert forecasts_for(topology, live, trends, "CB-01") == ()


def test_draining_ups_predicts_exhaustion_only_when_mains_lost(topology):
    trends = FieldTrends({"CB-01": {"battery_slope": -0.001}})
    on_grid = _live(CB_01={"its_cabinet_ups_battery_ratio": 0.4})
    assert forecasts_for(topology, on_grid, trends, "CB-01") == ()

    on_ups = _live(CB_01={"its_cabinet_power_supply_ok": 0, "its_cabinet_ups_battery_ratio": 0.4})
    forecasts = forecasts_for(topology, on_ups, trends, "CB-01")
    assert [item.kind for item in forecasts] == ["ups_exhaustion"]
    assert forecasts[0].eta_seconds == pytest.approx(400)


def test_dropping_bitrate_predicts_lens_degradation(topology):
    # 3000 kbps, threshold 0.6 * 4096 = 2457.6, falling 1 kbps/s -> ~542s.
    live = _live(CAM_01={"its_camera_bitrate_kbps": 3000})
    trends = FieldTrends({"CAM-01": {"bitrate_slope": -1.0}})
    forecasts = forecasts_for(topology, live, trends, "CAM-01")
    assert [item.kind for item in forecasts] == ["lens_degradation"]
    assert forecasts[0].eta_seconds == pytest.approx(542.4)


def test_forecast_beyond_horizon_is_ignored(topology):
    live = _live(CAM_01={"its_camera_bitrate_kbps": 4000})
    slope = -(4000 - 0.6 * 4096) / (FORECAST_HORIZON_S * 2)
    trends = FieldTrends({"CAM-01": {"bitrate_slope": slope}})
    assert forecasts_for(topology, live, trends, "CAM-01") == ()


def test_score_as_dict_is_json_ready(topology):
    live = _live(CB_01={"its_cabinet_temperature_celsius": 48})
    trends = FieldTrends({"CB-01": {"temperature_slope": 0.1}})
    payload = score_node(topology, live, trends, "CB-01").as_dict()
    json.dumps(payload)
    assert set(payload) == {"score", "grade", "components", "forecasts"}
    assert payload["forecasts"][0]["kind"] == "overheat"


@pytest.mark.parametrize(
    "seconds, text",
    [(45, "45 giây"), (170, "3 phút"), (5400, "1.5 giờ"), (3 * 86400, "3 ngày")],
)
def test_format_eta(seconds, text):
    assert format_eta(seconds) == text


@pytest.mark.asyncio
async def test_query_trends_maps_series_to_nodes():
    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        if "temperature" in query:
            result = [{"metric": {"cabinet_id": "CB-01", "site": "nga-tu-so"}, "value": [0, "0.12"]}]
        elif "its_device_up" in query:
            result = [{"metric": {"device_id": "CAM-01"}, "value": [0, "0.75"]}]
        else:
            result = []
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})

    trends = await query_trends("http://prom:9090", transport=httpx.MockTransport(handler))
    assert trends.value("CB-01", "temperature_slope") == pytest.approx(0.12)
    assert trends.value("CAM-01", "availability") == pytest.approx(0.75)
    assert trends.value("CAM-01", "bitrate_slope") is None


def test_crossing_the_threshold_never_raises_the_score(topology):
    rising = FieldTrends({"CB-01": {"temperature_slope": 0.1}})
    before = score_node(topology, _live(CB_01={"its_cabinet_temperature_celsius": 64.8, "its_cabinet_fan_rpm": 0}), rising, "CB-01")
    after = score_node(topology, _live(CB_01={"its_cabinet_temperature_celsius": 65.5, "its_cabinet_fan_rpm": 0}), rising, "CB-01")
    assert after.score <= before.score
    trend = next(item for item in after.components if item.key == "trend")
    assert trend.score == 0 and "vượt ngưỡng" in trend.detail


def test_camera_already_below_quality_threshold_has_no_trend_credit(topology):
    live = _live(CAM_01={"its_camera_bitrate_kbps": 2000})
    result = score_node(topology, live, FieldTrends({"CAM-01": {"bitrate_slope": -1.0}}), "CAM-01")
    trend = next(item for item in result.components if item.key == "trend")
    assert trend.score == 0
