from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import AnyHttpUrl
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.policy import ActionPolicy
from aiops_its.actions.registry import build_default_action_registry
from aiops_its.agent.tools import build_default_tool_registry, build_system_tool_registry, build_target_tool_registry
from aiops_its.agent.tools.its import (
    ComputeItsBlastRadiusTool,
    InspectItsFieldStateTool,
    InspectItsIncidentTool,
    InspectItsTopologyTool,
    ListItsIncidentsTool,
    LocateItsUpstreamFailureTool,
    ProposeItsPoeResetTool,
    ProposeItsRebootTool,
    ProposeItsWorkOrderTool,
    QueryItsDeviceEventsTool,
    QueryItsMetricHistoryTool,
)
from aiops_its.agent.tools.its.history import summarize_series
from aiops_its.chat_sessions.persistence import IncidentCaseModel
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.evidence import EvidenceItem
from aiops_its.targets.models import OperationalTargetContext

ITS_READ_TOOLS = {
    "inspect_its_topology",
    "inspect_its_field_state",
    "locate_its_upstream_failure",
    "compute_its_blast_radius",
    "query_its_metric_history",
    "query_its_device_events",
}
ITS_INCIDENT_TOOLS = {"list_its_incidents", "inspect_its_incident"}
ITS_ACTION_TOOLS = {"its_reset_poe_port", "its_reboot_device", "its_create_field_work_order"}


def sample(metric, value, **labels):
    return {"metric": {"__name__": metric, **labels}, "value": [1_790_000_000, str(value)]}


def healthy_site(site="nga-tu-so", cabinet="CB-01", switch="SW-01", uplink="FIBER-NTS-01", devices=("CAM-01", "CAM-02", "IOT-01")):
    series = [
        sample("its_cabinet_power_supply_ok", 1, cabinet_id=cabinet, site=site),
        sample("its_cabinet_ups_battery_ratio", 1, cabinet_id=cabinet, site=site),
        sample("its_cabinet_temperature_celsius", 34.0, cabinet_id=cabinet, site=site),
        sample("its_cabinet_fan_rpm", 2400, cabinet_id=cabinet, site=site),
        sample("its_switch_up", 1, switch_id=switch, cabinet_id=cabinet, site=site),
        sample("its_uplink_up", 1, uplink_id=uplink, site=site),
    ]
    for device in devices:
        series.append(sample("its_device_up", 1, device_id=device, site=site))
        series.append(sample("its_switch_port_poe_watts", 6.5, device_id=device, site=site))
    return series


def override(series, metric, node_label, node_id, value):
    return [
        sample(metric, value, **{k: v for k, v in item["metric"].items() if k != "__name__"})
        if item["metric"]["__name__"] == metric and item["metric"].get(node_label) == node_id
        else item
        for item in series
    ]


def power_outage():
    series = override(healthy_site(), "its_cabinet_power_supply_ok", "cabinet_id", "CB-01", 0)
    series = override(series, "its_cabinet_ups_battery_ratio", "cabinet_id", "CB-01", 0)
    series = override(series, "its_switch_up", "switch_id", "SW-01", 0)
    for device in ("CAM-01", "CAM-02", "IOT-01"):
        series = override(series, "its_device_up", "device_id", device, 0)
    return series


def camera_hang(device="CAM-02"):
    return override(healthy_site(), "its_device_up", "device_id", device, 0)


def prometheus(series):
    """Instant selector queries return ``series``; trend queries return nothing."""

    def handler(request: httpx.Request) -> httpx.Response:
        result = series if request.url.params["query"].startswith("{") else []
        return httpx.Response(200, json={"status": "success", "data": {"result": result}})

    return httpx.MockTransport(handler)


def prometheus_down():
    return httpx.MockTransport(lambda request: httpx.Response(503))


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


@pytest.fixture
def action_service():
    service = AsyncMock()
    service.propose = AsyncMock(
        return_value=SimpleNamespace(
            id="act-1",
            state=SimpleNamespace(value="awaiting_approval"),
            fingerprint="f" * 64,
            action_name="its_reset_poe_port",
        )
    )
    return service


# -- topology --------------------------------------------------------------


async def test_topology_tool_lists_dependency_chain(topology):
    result = await InspectItsTopologyTool(topology=topology).safe_execute(node_id="CAM-01")

    assert result.status == "success"
    assert result.data["node"]["kind"] == "device"
    assert result.data["node"]["device_type"] == "camera"
    assert result.data["cabinet"] == "CB-01"
    assert {"SW-01", "CB-01", "FIBER-NTS-01"} <= {item["id"] for item in result.data["upstream"]}
    assert result.data["downstream"] == []


async def test_topology_tool_rejects_unknown_node(topology):
    result = await InspectItsTopologyTool(topology=topology).safe_execute(node_id="CAM-99")

    assert result.status == "error"
    assert "CAM-99" in result.summary


async def test_blast_radius_tool_expands_to_dependents(topology):
    result = await ComputeItsBlastRadiusTool(topology=topology).safe_execute(node_ids=["CB-01"])

    assert result.status == "success"
    assert result.data["devices"] == ["CAM-01", "CAM-02", "IOT-01"]
    assert result.data["switches"] == ["SW-01"]
    assert result.data["sites"] == ["nga-tu-so"]


# -- live field state ------------------------------------------------------


async def test_field_state_tool_classifies_nodes(topology):
    tool = InspectItsFieldStateTool(topology=topology, transport=prometheus(power_outage()))
    result = await tool.safe_execute(site_id="nga-tu-so")

    assert result.status == "success"
    nodes = result.data["nodes"]
    assert nodes["CB-01"]["health"] == "offline"
    assert nodes["CAM-01"]["health"] == "offline"
    assert nodes["FIBER-NTS-01"]["health"] == "online"
    assert "CB-01" in result.summary


async def test_field_state_tool_filters_requested_nodes(topology):
    tool = InspectItsFieldStateTool(topology=topology, transport=prometheus(camera_hang()))
    result = await tool.safe_execute(node_ids=["CAM-02", "CAM-01"])

    assert set(result.data["nodes"]) == {"CAM-01", "CAM-02"}
    assert result.data["nodes"]["CAM-02"]["health"] == "offline"


async def test_field_state_tool_reports_unavailable_telemetry(topology):
    tool = InspectItsFieldStateTool(topology=topology, transport=prometheus_down())
    result = await tool.safe_execute(site_id="nga-tu-so")

    assert result.status == "error"
    assert result.error == "FieldStateUnavailable"


async def test_field_state_tool_rejects_unknown_node(topology):
    tool = InspectItsFieldStateTool(topology=topology, transport=prometheus(healthy_site()))
    result = await tool.safe_execute(node_ids=["CAM-99"])

    assert result.status == "error"


# -- upstream failure ------------------------------------------------------


async def test_upstream_failure_tool_points_past_symptoms_to_cabinet(topology):
    tool = LocateItsUpstreamFailureTool(topology=topology, transport=prometheus(power_outage()))
    result = await tool.safe_execute(node_id="CAM-01")

    assert result.status == "success"
    assert result.data["suspected_root"]["node_id"] == "CB-01"
    assert result.data["remote_remediation_applicable"] is False
    assert result.data["blast_radius"]["devices"] == ["CAM-01", "CAM-02", "IOT-01"]
    assert result.data["root_kind"] == "cabinet"
    assert result.data["healthy_upstream"] == ["FIBER-NTS-01"]
    assert result.data["recommended_action"] == {
        "tool": "its_create_field_work_order",
        "node_id": "CB-01",
        "category": "power",
        "priority": "P1",
    }
    assert "CAM-01 is a downstream symptom of CB-01" in result.summary
    assert [item.type for item in result.evidence_items] == ["TOPOLOGY"]


async def test_upstream_failure_tool_blames_device_when_dependencies_are_healthy(topology):
    tool = LocateItsUpstreamFailureTool(topology=topology, transport=prometheus(camera_hang()))
    result = await tool.safe_execute(node_id="CAM-02")

    assert result.data["suspected_root"]["node_id"] == "CAM-02"
    assert result.data["remote_remediation_applicable"] is True
    assert result.data["root_kind"] == "device"
    assert set(result.data["healthy_upstream"]) == {"SW-01", "CB-01", "FIBER-NTS-01"}
    assert result.data["recommended_action"] == {
        "tool": "its_reset_poe_port",
        "device_id": "CAM-02",
        "switch_id": "SW-01",
        "switch_port": "2",
    }
    assert "PoE reset (port 2 of SW-01)" in result.summary


async def test_upstream_failure_tool_reports_no_failure(topology):
    tool = LocateItsUpstreamFailureTool(topology=topology, transport=prometheus(healthy_site()))
    result = await tool.safe_execute(node_id="CAM-01")

    assert result.status == "success"
    assert result.data["suspected_root"] is None
    assert result.data["remote_remediation_applicable"] is False


# -- action proposals ------------------------------------------------------


async def test_poe_reset_proposal_targets_the_field_device(topology, action_service):
    tool = ProposeItsPoeResetTool(action_service, topology=topology, transport=prometheus(camera_hang()))
    result = await tool.safe_execute(device_id="CAM-02", reason="camera PoE hang")

    assert result.status == "awaiting_approval"
    kwargs = action_service.propose.await_args.kwargs
    assert kwargs["action_name"] == "its_reset_poe_port"
    assert kwargs["arguments"] == {"device_id": "CAM-02"}
    assert kwargs["reason"] == "camera PoE hang"
    assert kwargs["preconditions"]["field_state"] == "device_offline"

    # The proposal must pass the real argument schema and target allowlist.
    definition = build_default_action_registry().get("its_reset_poe_port")
    definition.arguments_schema.model_validate(kwargs["arguments"])
    assert ActionPolicy().evaluate(definition, kwargs["target"], ["actions:approve"]).allowed


async def test_reboot_proposal_uses_device_kind_from_topology(topology, action_service):
    series = override(camera_hang("IOT-01"), "its_device_up", "device_id", "IOT-01", 0)
    tool = ProposeItsRebootTool(action_service, topology=topology, transport=prometheus(series))
    await tool.safe_execute(device_id="IOT-01")

    target = action_service.propose.await_args.kwargs["target"]
    assert (target.cluster, target.namespace, target.resource_kind, target.resource_name) == (
        "its-field",
        "nga-tu-so",
        "Sensor",
        "IOT-01",
    )


async def test_proposal_blocked_when_an_upstream_dependency_failed(topology, action_service):
    tool = ProposeItsPoeResetTool(action_service, topology=topology, transport=prometheus(power_outage()))
    result = await tool.safe_execute(device_id="CAM-01")

    assert result.status == "error"
    assert result.error == "UpstreamFailure"
    assert "CB-01" in result.summary
    action_service.propose.assert_not_awaited()


async def test_proposal_blocked_for_healthy_device(topology, action_service):
    tool = ProposeItsRebootTool(action_service, topology=topology, transport=prometheus(healthy_site()))
    result = await tool.safe_execute(device_id="CAM-01")

    assert result.status == "error"
    assert result.error == "DeviceHealthy"
    action_service.propose.assert_not_awaited()


async def test_proposal_rejects_non_device_nodes(topology, action_service):
    tool = ProposeItsPoeResetTool(action_service, topology=topology, transport=prometheus(healthy_site()))
    result = await tool.safe_execute(device_id="SW-01")

    assert result.status == "error"
    action_service.propose.assert_not_awaited()


async def test_proposal_still_created_when_telemetry_unavailable(topology, action_service):
    tool = ProposeItsPoeResetTool(action_service, topology=topology, transport=prometheus_down())
    result = await tool.safe_execute(device_id="CAM-02")

    assert result.status == "awaiting_approval"
    assert action_service.propose.await_args.kwargs["preconditions"]["field_state"] == "unavailable"


async def test_upstream_failure_refusal_points_to_work_order(topology, action_service):
    tool = ProposeItsRebootTool(action_service, topology=topology, transport=prometheus(power_outage()))
    result = await tool.safe_execute(device_id="CAM-02")

    assert "its_create_field_work_order for CB-01" in result.summary


async def test_work_order_proposal_targets_infrastructure_node(topology, action_service):
    tool = ProposeItsWorkOrderTool(action_service, topology=topology)
    result = await tool.safe_execute(
        node_id="CB-01", category="power", priority="P1", summary="Mains lost, UPS exhausted since 08:02"
    )

    assert result.status == "awaiting_approval"
    kwargs = action_service.propose.await_args.kwargs
    assert kwargs["action_name"] == "its_create_field_work_order"
    assert kwargs["arguments"] == {
        "node_id": "CB-01",
        "category": "power",
        "priority": "P1",
        "summary": "Mains lost, UPS exhausted since 08:02",
    }
    assert "3 device(s)" in kwargs["blast_radius"]

    definition = build_default_action_registry().get("its_create_field_work_order")
    definition.arguments_schema.model_validate(kwargs["arguments"])
    assert ActionPolicy().evaluate(definition, kwargs["target"], ["actions:approve"]).allowed
    assert (kwargs["target"].resource_kind, kwargs["target"].namespace) == ("Cabinet", "nga-tu-so")


@pytest.mark.parametrize("node_id", ["nga-tu-so", "CB-99"])
async def test_work_order_rejects_sites_and_unknown_nodes(topology, action_service, node_id):
    tool = ProposeItsWorkOrderTool(action_service, topology=topology)
    result = await tool.safe_execute(node_id=node_id, category="other", priority="P3", summary="check")

    assert result.status == "error"
    action_service.propose.assert_not_awaited()


# -- history ---------------------------------------------------------------


def evidence(parsed, kind="METRIC"):
    return EvidenceItem(
        id="ev-test",
        type=kind,
        query_template_id="test",
        parameters={},
        time_range={"start": "a", "end": "b"},
        checksum="c",
        redacted_excerpt="x",
        freshness=datetime.now(timezone.utc),
        parsed=parsed,
    )


def series(*values):
    return {"labels": {}, "values": [{"timestamp": 1_790_000_000 + i * 15, "value": v} for i, v in enumerate(values)]}


def test_series_summary_counts_state_transitions():
    summary = summarize_series(series(1, 1, 0, 1, 0, 0)["values"], state=True)

    assert summary["transitions"] == 3
    assert summary["up_ratio"] == 0.5
    assert summary["last"] == 0


async def test_metric_history_uses_template_for_node_kind(topology):
    prom = AsyncMock()
    prom.query = AsyncMock(return_value=[evidence([series(48.0, 52.5, 57.1)])])
    tool = QueryItsMetricHistoryTool(topology=topology, prom_client=prom)
    result = await tool.safe_execute(node_id="CB-01", metric="temperature", duration_minutes=60)

    assert result.status == "success"
    template_id, params, *_ = prom.query.await_args.args
    assert (template_id, params) == ("its_cabinet_temperature", {"service": "CB-01"})
    assert result.data["series"][0] == {"samples": 3, "first": 48.0, "last": 57.1, "min": 48.0, "max": 57.1}
    assert "48 -> 57.1" in result.summary
    assert len(result.evidence_items) == 1


async def test_metric_history_rejects_metric_of_other_node_kind(topology):
    prom = AsyncMock()
    result = await QueryItsMetricHistoryTool(topology=topology, prom_client=prom).safe_execute(
        node_id="SW-01", metric="temperature"
    )

    assert result.error == "MetricNotApplicable"
    assert "availability" in result.summary
    prom.query.assert_not_awaited()


async def test_metric_history_reports_empty_window(topology):
    prom = AsyncMock()
    prom.query = AsyncMock(return_value=[])
    result = await QueryItsMetricHistoryTool(topology=topology, prom_client=prom).safe_execute(
        node_id="CAM-01", metric="availability"
    )

    assert result.status == "empty"


async def test_device_events_are_returned_oldest_first(topology):
    records = [
        {
            "timestamp": "2026-09-28T08:02:10Z",
            "severity": "ERROR",
            "event_type": "device_down",
            "message": "CAM-01 down",
            "attributes": {"device_id": "CAM-01"},
        },
        {
            "timestamp": "2026-09-28T08:02:00Z",
            "severity": "ERROR",
            "event_type": "mains_lost",
            "message": "CB-01 mains lost",
            "attributes": {"device_id": "CB-01"},
        },
    ]
    loki = AsyncMock()
    loki.query = AsyncMock(return_value=[evidence(records, kind="LOG")])
    result = await QueryItsDeviceEventsTool(topology=topology, loki_client=loki).safe_execute(node_id="CB-01")

    assert [event["event"] for event in result.data["events"]] == ["mains_lost", "device_down"]
    assert loki.query.await_args.kwargs["log_type"] == "its_device_json"
    assert "mains_lost (CB-01)" in result.summary


async def test_device_events_reject_sites(topology):
    loki = AsyncMock()
    result = await QueryItsDeviceEventsTool(topology=topology, loki_client=loki).safe_execute(node_id="nga-tu-so")

    assert result.error == "SiteNotSupported"
    loki.query.assert_not_awaited()


# -- incidents -------------------------------------------------------------


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(
            IncidentCaseModel(
                id="inc-1",
                correlation_key="topology:nga-tu-so",
                status="OPEN",
                title="Mất điện tủ CB-01",
                opened_at=datetime(2026, 9, 28, 8, 0, tzinfo=timezone.utc),
                context_snapshot={
                    "its": {
                        "sites": ["nga-tu-so"],
                        "root_nodes": ["CB-01"],
                        "roles": {
                            "a-power": {"role": "root", "alert_name": "ITSCabinetPowerFailure", "node_id": "CB-01"},
                            "a-cam01": {"role": "symptom", "alert_name": "ITSCameraOffline", "node_id": "CAM-01"},
                        },
                        "blast_radius": {"devices": ["CAM-01", "CAM-02", "IOT-01"]},
                    }
                },
            )
        )
        db.add(IncidentCaseModel(id="inc-k8s", correlation_key="service:checkout", status="OPEN", title="k8s"))
        await db.commit()
    yield factory
    await engine.dispose()


async def test_list_incidents_tool_returns_only_topology_incidents(session_factory):
    result = await ListItsIncidentsTool(session_factory).safe_execute(status="ACTIVE")

    assert result.status == "success"
    assert [item["incident_id"] for item in result.data["incidents"]] == ["inc-1"]
    assert result.data["incidents"][0]["roots"] == ["ITSCabinetPowerFailure@CB-01"]
    assert result.data["incidents"][0]["symptom_count"] == 1


async def test_inspect_incident_tool_returns_alert_roles(session_factory):
    result = await InspectItsIncidentTool(session_factory).safe_execute(incident_id="inc-1")

    assert result.status == "success"
    roles = {item["alert_id"]: item["role"] for item in result.data["alerts"]}
    assert roles == {"a-cam01": "symptom", "a-power": "root"}


@pytest.mark.parametrize("incident_id", ["missing", "inc-k8s"])
async def test_inspect_incident_tool_rejects_non_its_incidents(session_factory, incident_id):
    result = await InspectItsIncidentTool(session_factory).safe_execute(incident_id=incident_id)

    assert result.status == "error"


# -- registry wiring -------------------------------------------------------


def _names(registry):
    return {tool.name for tool in registry.list_tools()}


def test_its_tools_absent_when_module_disabled(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)

    assert not _names(build_system_tool_registry()) & (ITS_READ_TOOLS | ITS_INCIDENT_TOOLS)


def test_system_registry_exposes_read_only_its_tools(monkeypatch, session_factory):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    registry = build_system_tool_registry(session_factory=session_factory)

    assert ITS_READ_TOOLS | ITS_INCIDENT_TOOLS <= _names(registry)
    assert all(registry.get(name).mode == "read" for name in ITS_READ_TOOLS | ITS_INCIDENT_TOOLS)


def test_default_registry_uses_dedicated_its_proposal_tools(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    registry = build_default_tool_registry(action_service=AsyncMock())

    assert ITS_READ_TOOLS <= _names(registry)
    assert isinstance(registry.get("its_reset_poe_port"), ProposeItsPoeResetTool)
    assert isinstance(registry.get("its_reboot_device"), ProposeItsRebootTool)
    assert isinstance(registry.get("its_create_field_work_order"), ProposeItsWorkOrderTool)


def test_system_registry_exposes_its_proposals_with_action_service(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)

    assert not _names(build_system_tool_registry()) & ITS_ACTION_TOOLS
    registry = build_system_tool_registry(action_service=AsyncMock())
    assert ITS_ACTION_TOOLS <= _names(registry)
    # Only ITS proposals open up in system scope; workload actions stay target-scoped.
    assert registry.get("scale_workload") is None


def test_its_proposal_tools_hidden_when_module_disabled(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    registry = build_default_tool_registry(action_service=AsyncMock())

    assert not _names(registry) & ITS_ACTION_TOOLS


def test_target_registry_excludes_its_field_tools(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    context = OperationalTargetContext(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        cluster="kind-kind",
        namespace="test-hotel-reservation",
        frontend_url=AnyHttpUrl("http://127.0.0.1:32010"),
        telemetry_source_id="aiopslab-cluster",
        service_ids=("frontend",),
        observed_state="READY",
        observed_at=datetime.now(timezone.utc),
        target_generation="generation-7",
        allowed_operations=frozenset({"inspect"}),
    )
    registry = build_target_tool_registry(context, action_service=AsyncMock())

    assert not _names(registry) & (ITS_READ_TOOLS | ITS_ACTION_TOOLS)


async def test_upstream_failure_tool_sends_crew_when_real_host_is_silent(topology):
    series = camera_hang()
    series.append(sample("its_device_host_reachable", 0, device_id="CAM-02", site="nga-tu-so"))
    tool = LocateItsUpstreamFailureTool(topology=topology, transport=prometheus(series))
    result = await tool.safe_execute(node_id="CAM-02")

    assert result.data["suspected_root"]["node_id"] == "CAM-02"
    assert result.data["host_silent"] is True
    assert result.data["remote_remediation_applicable"] is False
    assert result.data["recommended_action"] == {
        "tool": "its_create_field_work_order",
        "node_id": "CAM-02",
        "category": "device_hardware",
        "priority": "P2",
    }
    assert "will not help" in result.summary
    assert "host=SILENT" in result.data["excerpt"]


async def test_upstream_failure_tool_still_resets_hung_real_firmware(topology):
    series = camera_hang()
    series.append(sample("its_device_host_reachable", 1, device_id="CAM-02", site="nga-tu-so"))
    tool = LocateItsUpstreamFailureTool(topology=topology, transport=prometheus(series))
    result = await tool.safe_execute(node_id="CAM-02")

    assert result.data["host_silent"] is False
    assert result.data["recommended_action"]["tool"] == "its_reset_poe_port"
    assert "host=ALIVE" in result.data["excerpt"]
