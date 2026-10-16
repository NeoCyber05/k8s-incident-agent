from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest
from aiops_its.alerts.domain import AlertRecord
from aiops_its.its.evidence import ItsTopologyEvidenceProvider
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.notifications.telegram import format_enrichment_message
from aiops_its.platform_kernel.config import settings
from aiops_its.rca.domain import RcaReport
from aiops_its.rca.evidence import EvidenceCollector
from aiops_its.rca.schemas import RcaAnalysisResult

WINDOW = {"start": "2026-09-28T07:50:00+00:00", "end": "2026-09-28T08:02:00+00:00"}


def sample(metric, value, **labels):
    return {"metric": {"__name__": metric, **labels}, "value": [1_790_000_000, str(value)]}


def power_outage_series():
    series = [
        sample("its_cabinet_power_supply_ok", 0, cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_cabinet_ups_battery_ratio", 0, cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_cabinet_temperature_celsius", 34.2, cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_switch_up", 0, switch_id="SW-01", cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_uplink_up", 1, uplink_id="FIBER-NTS-01", site="nga-tu-so"),
    ]
    for device in ("CAM-01", "CAM-02", "IOT-01"):
        series.append(sample("its_device_up", 0, device_id=device, cabinet_id="CB-01", site="nga-tu-so"))
        series.append(sample("its_switch_port_poe_watts", 0, device_id=device, site="nga-tu-so"))
    return series


def prometheus(series, seen_queries=None, trends=None):
    """Instant selector queries get ``series``; trend queries get ``trends[name]``."""

    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        if seen_queries is not None:
            seen_queries.append(query)
        if query.startswith("{"):
            result = series
        else:
            result = next((value for key, value in (trends or {}).items() if key in query), [])
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})

    return httpx.MockTransport(handler)


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


async def test_topology_evidence_points_to_most_upstream_failure(topology):
    queries: list[str] = []
    provider = ItsTopologyEvidenceProvider(
        topology, prometheus_url="http://prom", transport=prometheus(power_outage_series(), queries)
    )
    (item,) = await provider.collect({"device_id": "CAM-01", "cabinet_id": "CB-01", "site": "nga-tu-so"}, WINDOW)

    assert item.id == "ev-topology-nga-tu-so-CAM-01"
    assert item.type == "TOPOLOGY"
    assert 'site="nga-tu-so"' in queries[0]
    assert item.metadata["suspected_root"] == {"node_id": "CB-01", "reason": "mains lost, UPS exhausted"}
    assert len(item.metadata["blast_radius"]["devices"]) == 12
    assert item.metadata["down_devices"] == ["CAM-01", "CAM-02", "IOT-01"]
    assert "MOST UPSTREAM OBSERVED FAILURE on the dependency path of CAM-01: CB-01" in item.redacted_excerpt
    assert "CB-01 [cabinet] mains=LOST ups=0%" in item.redacted_excerpt


async def test_isolated_camera_has_local_root_and_single_device_radius(topology):
    series = [
        sample("its_cabinet_power_supply_ok", 1, cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_switch_up", 1, switch_id="SW-01", site="nga-tu-so"),
        sample("its_uplink_up", 1, uplink_id="FIBER-NTS-01", site="nga-tu-so"),
        sample("its_device_up", 1, device_id="CAM-01", site="nga-tu-so"),
        sample("its_device_up", 0, device_id="CAM-02", site="nga-tu-so"),
    ]
    provider = ItsTopologyEvidenceProvider(topology, prometheus_url="http://prom", transport=prometheus(series))
    (item,) = await provider.collect({"device_id": "CAM-02", "site": "nga-tu-so"}, WINDOW)
    assert item.metadata["suspected_root"]["node_id"] == "CAM-02"
    assert item.metadata["blast_radius"]["devices"] == ["CAM-02"]


async def test_topology_evidence_includes_overheat_forecast(topology):
    series = [
        sample("its_cabinet_power_supply_ok", 1, cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_cabinet_temperature_celsius", 48, cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_cabinet_fan_rpm", 0, cabinet_id="CB-01", site="nga-tu-so"),
    ]
    trends = {"its_cabinet_temperature_celsius": [{"metric": {"cabinet_id": "CB-01"}, "value": [0, "0.1"]}]}
    provider = ItsTopologyEvidenceProvider(
        topology, prometheus_url="http://prom", transport=prometheus(series, trends=trends)
    )
    (item,) = await provider.collect({"cabinet_id": "CB-01", "site": "nga-tu-so"}, WINDOW)
    assert item.metadata["forecasts"] == [{"node_id": "CB-01", "kind": "overheat", "eta_seconds": 170}]
    assert "FORECAST overheat: its_cabinet_temperature_celsius 48.00 -> 65.00 in ~170s" in item.redacted_excerpt


async def test_topology_evidence_survives_prometheus_outage(topology):
    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    provider = ItsTopologyEvidenceProvider(topology, prometheus_url="http://prom", transport=transport)
    (item,) = await provider.collect({"cabinet_id": "CB-01", "site": "nga-tu-so"}, WINDOW)
    assert item.metadata["live_state_available"] is False
    assert "LIVE FIELD STATE: UNAVAILABLE" in item.redacted_excerpt
    assert item.metadata["blast_radius"]["root_id"] == "CB-01"


async def test_unknown_node_yields_no_evidence(topology):
    provider = ItsTopologyEvidenceProvider(topology, prometheus_url="http://prom", transport=prometheus([]))
    assert await provider.collect({"device_id": "CAM-99"}, WINDOW) == []


class _EmptyClient:
    async def query(self, *args, **kwargs):
        return []


class _StubProvider:
    def __init__(self):
        self.calls = 0

    async def collect(self, labels, window):
        self.calls += 1
        return []


def its_alert(**labels):
    return AlertRecord.raise_alert(
        "fp-1",
        "ITSCameraOffline",
        "CAM-01",
        "development",
        "critical",
        datetime(2026, 9, 28, 8, tzinfo=timezone.utc),
        labels={"domain": "its", "device_id": "CAM-01", "site": "nga-tu-so", **labels},
    )


@pytest.mark.parametrize("enabled, expected_calls", [(True, 1), (False, 0)])
async def test_collector_adds_topology_evidence_only_for_enabled_its(monkeypatch, enabled, expected_calls):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", enabled)
    stub = _StubProvider()
    collector = EvidenceCollector(prom_client=_EmptyClient(), loki_client=_EmptyClient(), its_evidence_provider=stub)
    await collector.collect(its_alert())
    assert stub.calls == expected_calls


def test_root_cause_causal_chain_is_optional_and_cited():
    result = RcaAnalysisResult.model_validate(
        {
            "summary": "s",
            "overall_confidence": 0.9,
            "root_causes": [
                {
                    "rank": 1,
                    "title": "Mất nguồn tủ CB-01",
                    "explanation": "e",
                    "confidence": 0.9,
                    "evidence_ids": ["ev-a"],
                    "causal_chain": [
                        {"from_node": "CB-01", "to_node": "SW-01", "mechanism": "m", "evidence_ids": ["ev-b"]}
                    ],
                },
                {"rank": 2, "title": "t", "explanation": "e", "confidence": 0.1, "evidence_ids": ["ev-c"]},
            ],
        }
    )
    assert result.root_causes[0].cited_evidence_ids() == ["ev-a", "ev-b"]
    assert result.root_causes[1].causal_chain == []


def report_with_chain():
    return RcaReport(
        id="r",
        run_id="run",
        summary="Tủ CB-01 mất nguồn",
        root_causes=[
            {
                "rank": 1,
                "title": "Mất nguồn lưới tủ CB-01",
                "explanation": "e",
                "confidence": 0.92,
                "evidence_ids": ["ev-topology-nga-tu-so-CAM-01"],
                "causal_chain": [
                    {"from_node": "CB-01", "to_node": "SW-01", "mechanism": "UPS cạn", "evidence_ids": []},
                    {"from_node": "SW-01", "to_node": "CAM-01", "mechanism": "Mất PoE", "evidence_ids": []},
                ],
            }
        ],
        suggested_actions=[{"priority": 1, "action": "Cử đội kiểm tra nguồn", "reason": "r", "risk": "LOW"}],
        missing_data=[],
        overall_confidence=0.9,
        created_at=datetime(2026, 9, 28, tzinfo=timezone.utc),
    )


def test_telegram_enrichment_shows_causal_chain_and_blast_radius_for_its(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    text = format_enrichment_message(its_alert(), report_with_chain(), ui_base_url="http://ui")
    assert "Causal chain:\n  CB-01 → SW-01: UPS cạn\n  SW-01 → CAM-01: Mất PoE" in text
    assert "Blast radius (CB-01): 12 device(s)" in text
    assert "depend on cabinet CB-01 for power and on SW-01, SW-01-IOT for connectivity" in text
    assert "They are symptoms of CB-01, not separate faults." in text


def test_telegram_enrichment_unchanged_for_generic_alerts(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    alert = AlertRecord.raise_alert(
        "fp", "HighErrorRate", "sample-service", "development", "critical", datetime.now(timezone.utc)
    )
    text = format_enrichment_message(alert, report_with_chain(), ui_base_url="http://ui")
    assert "Causal chain" not in text and "Blast radius" not in text


def _site_series(*, switch_up=None, down=("CAM-01", "CAM-02", "IOT-01")):
    series = [
        sample("its_cabinet_power_supply_ok", 1, cabinet_id="CB-01", site="nga-tu-so"),
        sample("its_uplink_up", 1, uplink_id="FIBER-NTS-01", site="nga-tu-so"),
    ]
    if switch_up is not None:
        series.append(sample("its_switch_up", switch_up, switch_id="SW-01", site="nga-tu-so"))
    for device in ("CAM-01", "CAM-02", "IOT-01", "AIR_QUALITY-01", "RAIN_GAUGE-01", "WIND_SENSOR-01"):
        series.append(sample("its_device_up", 0 if device in down else 1, device_id=device, site="nga-tu-so"))
    return series


@pytest.mark.parametrize("switch_up,reason", [
    (None, "inferred: no switch telemetry, 3/3 downstream devices unreachable"),
    (1, "inferred: 3/3 downstream devices unreachable together while switch reports up"),
])
async def test_silent_or_healthy_switch_is_inferred_as_common_cause(topology, switch_up, reason):
    provider = ItsTopologyEvidenceProvider(
        topology, prometheus_url="http://prom", transport=prometheus(_site_series(switch_up=switch_up))
    )
    (item,) = await provider.collect({"device_id": "CAM-01", "site": "nga-tu-so"}, WINDOW)
    assert item.metadata["suspected_root"] == {"node_id": "SW-01", "reason": reason}


async def test_two_coincident_device_faults_do_not_implicate_the_switch(topology):
    provider = ItsTopologyEvidenceProvider(
        topology, prometheus_url="http://prom",
        transport=prometheus(_site_series(switch_up=None, down=("CAM-01", "CAM-02"))),
    )
    (item,) = await provider.collect({"device_id": "CAM-01", "site": "nga-tu-so"}, WINDOW)
    assert item.metadata["suspected_root"]["node_id"] == "CAM-01"
