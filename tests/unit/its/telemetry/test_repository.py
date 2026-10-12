from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aiops_its.its.readings import CabinetReading, DeviceReading, FieldSnapshot
from aiops_its.its.telemetry.documents import TELEMETRY_COLLECTION
from aiops_its.its.telemetry.repository import TelemetryRepository
from aiops_its.its.telemetry.schema import telemetry_collection_spec
from aiops_its.platform_kernel.mongo_schema import ensure_schema


@pytest.fixture
async def repository(mongo_db):
    await ensure_schema(mongo_db, (telemetry_collection_spec(7 * 24 * 3600),))
    return TelemetryRepository(mongo_db)


@pytest.fixture
def sample_time() -> float:
    # Recent whole seconds survive TTL and round-trip through BSON exactly.
    return float(int(datetime.now(timezone.utc).timestamp()) - 120)


def _snapshot(taken_at: float, bitrate: float) -> FieldSnapshot:
    return FieldSnapshot(
        taken_at=taken_at,
        devices=(
            DeviceReading(
                device_id="CAM-01", device_type="camera", site="s1", cabinet_id="CB-01",
                switch_id="SW-01", port="1", up=True, bitrate_kbps=bitrate,
            ),
        ),
        cabinets=(
            CabinetReading(cabinet_id="CB-01", site="s1", power_supply_ok=True,
                           ups_battery_ratio=1.0, temperature_celsius=30.0, fan_rpm=2000.0),
        ),
    )


async def test_insert_snapshot_stores_one_measurement_per_node(repository, mongo_db, sample_time):
    inserted = await repository.insert_snapshot(_snapshot(sample_time, 4000.0))
    assert inserted == 2
    assert await mongo_db[TELEMETRY_COLLECTION].count_documents({}) == 2


async def test_insert_empty_snapshot_is_a_no_op(repository, sample_time):
    assert await repository.insert_snapshot(FieldSnapshot(taken_at=sample_time)) == 0


async def test_latest_returns_the_newest_sample_of_a_node(repository, sample_time):
    await repository.insert_snapshot(_snapshot(sample_time, 1000.0))
    await repository.insert_snapshot(_snapshot(sample_time + 60, 2000.0))
    latest = await repository.latest("CAM-01")
    assert latest["bitrate_kbps"] == 2000.0
    assert latest["ts"] == datetime.fromtimestamp(sample_time + 60, tz=timezone.utc)
    assert "_id" not in latest
    assert await repository.latest("CAM-404") is None


async def test_latest_uses_the_node_index(repository, mongo_db, assert_uses_index, sample_time):
    await repository.insert_snapshot(_snapshot(sample_time, 1000.0))
    await assert_uses_index(
        mongo_db[TELEMETRY_COLLECTION], filter={"meta.id": "CAM-01"}, sort=[("ts", -1)]
    )
