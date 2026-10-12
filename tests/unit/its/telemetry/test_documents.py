# tests/unit/its/telemetry/test_documents.py
from __future__ import annotations

from datetime import datetime, timezone

from aiops_its.its.readings import CabinetReading, DeviceReading, FieldSnapshot, SwitchReading, UplinkReading
from aiops_its.its.telemetry.documents import snapshot_documents

TAKEN_AT = 1_790_000_000.0


def _snapshot() -> FieldSnapshot:
    return FieldSnapshot(
        taken_at=TAKEN_AT,
        devices=(
            DeviceReading(
                device_id="CAM-01", device_type="camera", site="nga-tu-so", cabinet_id="CB-01",
                switch_id="SW-01", port="1", up=True, poe_watts=6.5, bitrate_kbps=4000.0,
                baseline_bitrate_kbps=4200.0, fps=25.0, frame_drop_ratio=0.01,
                metrics={"lens_temp_c": 41.0},
            ),
            DeviceReading(
                device_id="CAM-02", device_type="camera", site="nga-tu-so", cabinet_id="CB-01",
                switch_id="SW-01", port="2", up=False, host_reachable=False, metrics={"stale": 1.0},
            ),
        ),
        cabinets=(
            CabinetReading(cabinet_id="CB-01", site="nga-tu-so", power_supply_ok=True,
                           ups_battery_ratio=0.9, temperature_celsius=38.0, fan_rpm=2100.0),
            CabinetReading(cabinet_id="CB-02", site="cau-giay", power_supply_ok=False,
                           ups_battery_ratio=0.5, temperature_celsius=40.0, fan_rpm=0.0, reachable=False),
        ),
        switches=(SwitchReading(switch_id="SW-01", site="nga-tu-so", cabinet_id="CB-01", up=True),),
        uplinks=(UplinkReading(uplink_id="UL-01", site="nga-tu-so", up=False),),
    )


def _by_id(docs):
    return {doc["meta"]["id"]: doc for doc in docs}


def test_every_node_becomes_one_document_at_snapshot_time():
    docs = snapshot_documents(_snapshot())
    assert len(docs) == 6
    expected_ts = datetime.fromtimestamp(TAKEN_AT, tz=timezone.utc)
    assert all(doc["ts"] == expected_ts for doc in docs)
    assert all(doc["ts"].tzinfo is not None for doc in docs)


def test_reachable_device_carries_measurements_and_catalog_metrics():
    cam = _by_id(snapshot_documents(_snapshot()))["CAM-01"]
    assert cam["meta"] == {
        "kind": "device", "id": "CAM-01", "site": "nga-tu-so", "cabinet_id": "CB-01", "device_type": "camera",
    }
    assert cam["up"] is True
    assert cam["bitrate_kbps"] == 4000.0
    assert cam["frame_drop_ratio"] == 0.01
    assert cam["metrics"] == {"lens_temp_c": 41.0}


def test_unreachable_device_has_no_invented_measurements():
    cam = _by_id(snapshot_documents(_snapshot()))["CAM-02"]
    assert cam["up"] is False
    assert cam["host_reachable"] is False
    for absent in ("bitrate_kbps", "fps", "frame_drop_ratio", "rtsp_response_latency_seconds", "metrics"):
        assert absent not in cam


def test_down_stream_preserves_independently_observed_rtsp_latency():
    snapshot = FieldSnapshot(
        taken_at=TAKEN_AT,
        devices=(
            DeviceReading(
                device_id="CAM-03", device_type="camera", site="nga-tu-so", cabinet_id="CB-01",
                switch_id="SW-01", port="3", up=False, host_reachable=True,
                rtsp_response_latency_seconds=0.125, metrics={"stale": 1.0},
            ),
        ),
    )

    cam = snapshot_documents(snapshot)[0]

    assert cam["up"] is False
    assert cam["host_reachable"] is True
    assert cam["rtsp_response_latency_seconds"] == 0.125
    for absent in ("poe_watts", "bitrate_kbps", "baseline_bitrate_kbps", "fps", "frame_drop_ratio", "metrics"):
        assert absent not in cam


def test_unreachable_cabinet_only_reports_reachability():
    docs = _by_id(snapshot_documents(_snapshot()))
    assert docs["CB-01"]["ups_battery_ratio"] == 0.9
    assert docs["CB-01"]["reachable"] is True
    assert docs["CB-02"] == {
        "ts": docs["CB-02"]["ts"], "meta": {"kind": "cabinet", "id": "CB-02", "site": "cau-giay"}, "reachable": False,
    }


def test_switch_and_uplink_report_up_state():
    docs = _by_id(snapshot_documents(_snapshot()))
    assert docs["SW-01"]["meta"] == {"kind": "switch", "id": "SW-01", "site": "nga-tu-so", "cabinet_id": "CB-01"}
    assert docs["SW-01"]["up"] is True
    assert docs["UL-01"]["meta"] == {"kind": "uplink", "id": "UL-01", "site": "nga-tu-so"}
    assert docs["UL-01"]["up"] is False


def test_empty_snapshot_yields_no_documents():
    assert snapshot_documents(FieldSnapshot(taken_at=TAKEN_AT)) == []
