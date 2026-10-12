from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from aiops_its.its.telemetry import analytics
from aiops_its.its.telemetry.documents import TELEMETRY_COLLECTION
from aiops_its.its.telemetry.schema import telemetry_collection_spec
from aiops_its.platform_kernel.mongo_schema import ensure_schema

T0 = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture
async def telemetry(mongo_db):
    await ensure_schema(mongo_db, (telemetry_collection_spec(365 * 24 * 3600),))
    return mongo_db[TELEMETRY_COLLECTION]


def _device(ts, device_id, site, up, bitrate=None):
    doc = {"ts": ts, "meta": {"kind": "device", "id": device_id, "site": site, "cabinet_id": "CB", "device_type": "camera"}, "up": up}
    if bitrate is not None:
        doc["bitrate_kbps"] = bitrate
        doc["frame_drop_ratio"] = 0.0
    return doc


async def test_device_trend_rolls_a_time_window(mongo_db, telemetry):
    bitrates = [1000.0, 2000.0, 3000.0, 4000.0, 5000.0]
    await telemetry.insert_many(
        [_device(T0 + timedelta(minutes=i), "CAM-01", "s1", True, b) for i, b in enumerate(bitrates)]
        + [_device(T0 + timedelta(minutes=1), "CAM-02", "s1", True, 99.0)]
    )
    points = await analytics.device_trend(
        mongo_db, "CAM-01", start=T0, end=T0 + timedelta(minutes=10), window_seconds=120
    )
    assert [p["bitrate_kbps"] for p in points] == bitrates
    # Window [-120 s, 0]: the last point averages minutes 2, 3 and 4.
    assert points[-1]["bitrate_avg"] == pytest.approx(4000.0)
    assert points[0]["bitrate_avg"] == pytest.approx(1000.0)
    assert points[-1]["up_ratio"] == pytest.approx(1.0)
    assert points[0]["ts"] == T0


async def test_device_trend_counts_down_samples_in_up_ratio(mongo_db, telemetry):
    await telemetry.insert_many(
        [
            _device(T0, "CAM-01", "s1", True, 1000.0),
            _device(T0 + timedelta(minutes=1), "CAM-01", "s1", False),
        ]
    )
    points = await analytics.device_trend(mongo_db, "CAM-01", start=T0, end=T0 + timedelta(hours=1), window_seconds=300)
    assert points[-1]["up_ratio"] == pytest.approx(0.5)
    assert points[-1]["bitrate_avg"] == pytest.approx(1000.0)  # $avg ignores the missing value


async def test_site_availability_ranks_worst_site_first(mongo_db, telemetry):
    docs = []
    for i in range(4):
        ts = T0 + timedelta(minutes=i)
        docs.append(_device(ts, "CAM-A1", "site-a", i != 0))  # 3/4 up
        docs.append(_device(ts, "CAM-A2", "site-a", True))  # 4/4 up
    docs += [_device(T0 + timedelta(minutes=i), "CAM-B1", "site-b", True) for i in range(2)]
    await telemetry.insert_many(docs)

    sites = await analytics.site_availability(mongo_db, start=T0, end=T0 + timedelta(hours=1))
    assert [s["site"] for s in sites] == ["site-a", "site-b"]
    assert sites[0]["availability"] == pytest.approx(7 / 8)
    assert sites[0]["worst_device_availability"] == pytest.approx(0.75)
    assert sites[0]["devices"] == 2
    assert sites[1]["availability"] == pytest.approx(1.0)


async def test_battery_forecast_derives_drain_rate_and_hours_left(mongo_db, telemetry):
    # Mains lost at T0: 0.90 -> 0.80 over one hour, a sample every 5 minutes.
    await telemetry.insert_many(
        [
            {
                "ts": T0 + timedelta(minutes=5 * i),
                "meta": {"kind": "cabinet", "id": "CB-01", "site": "s1"},
                "reachable": True,
                "power_supply_ok": False,
                "ups_battery_ratio": 0.90 - 0.10 * i / 12,
            }
            for i in range(13)
        ]
        + [{"ts": T0 + timedelta(minutes=61), "meta": {"kind": "cabinet", "id": "CB-01", "site": "s1"}, "reachable": False}]
    )
    forecast = await analytics.battery_forecast(
        mongo_db, "CB-01", start=T0, end=T0 + timedelta(hours=2), window_seconds=1800
    )
    assert forecast["ups_battery_ratio"] == pytest.approx(0.80)
    assert forecast["drain_per_hour"] == pytest.approx(-0.10)
    assert forecast["hours_to_empty"] == pytest.approx(8.0)
    assert forecast["power_supply_ok"] is False


async def test_battery_forecast_is_none_without_samples_and_null_when_not_draining(mongo_db, telemetry):
    assert await analytics.battery_forecast(mongo_db, "CB-404", start=T0, end=T0 + timedelta(hours=1), window_seconds=1800) is None
    await telemetry.insert_many(
        [
            {"ts": T0 + timedelta(minutes=i), "meta": {"kind": "cabinet", "id": "CB-02", "site": "s1"},
             "reachable": True, "power_supply_ok": True, "ups_battery_ratio": 1.0}
            for i in range(3)
        ]
    )
    forecast = await analytics.battery_forecast(mongo_db, "CB-02", start=T0, end=T0 + timedelta(hours=1), window_seconds=1800)
    assert forecast["drain_per_hour"] == pytest.approx(0.0)
    assert forecast["hours_to_empty"] is None


async def test_battery_forecast_restored_mains_suppresses_stale_discharge_projection(mongo_db, telemetry):
    await telemetry.insert_many(
        [
            {
                "ts": T0 + timedelta(minutes=minute),
                "meta": {"kind": "cabinet", "id": "CB-03", "site": "s1"},
                "reachable": True,
                "power_supply_ok": power_ok,
                "ups_battery_ratio": battery,
            }
            for minute, power_ok, battery in [(0, False, 0.9), (5, False, 0.5), (10, True, 0.6)]
        ]
    )

    forecast = await analytics.battery_forecast(
        mongo_db, "CB-03", start=T0, end=T0 + timedelta(hours=1), window_seconds=600
    )

    assert forecast["power_supply_ok"] is True
    assert forecast["ups_battery_ratio"] == pytest.approx(0.6)
    # The trailing slope still includes the outage; keep that observed diagnostic.
    assert forecast["drain_per_hour"] == pytest.approx(-1.8)
    assert forecast["hours_to_empty"] is None


async def test_pipelines_use_indexes(mongo_db, telemetry, assert_uses_index):
    await telemetry.insert_one(_device(T0, "CAM-01", "s1", True, 1000.0))
    end = T0 + timedelta(hours=1)
    await assert_uses_index(telemetry, pipeline=analytics.device_trend_pipeline("CAM-01", T0, end, 300))
    await assert_uses_index(telemetry, pipeline=analytics.site_availability_pipeline(T0, end))
    await assert_uses_index(telemetry, pipeline=analytics.battery_forecast_pipeline("CB-01", T0, end, 1800))
