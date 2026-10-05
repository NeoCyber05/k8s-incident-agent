"""ITS routing in the incident ReAct graph, the chat graph and the Telegram card."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import aiops_its.agent.chat.graph as chat_graph
from aiops_its.agent.chat.graph import run_chat_graph
from aiops_its.agent.chat.provider import FakeChatModelProvider
from aiops_its.agent.chat.schemas import ChatDecision, ChatToolCall
from aiops_its.agent.incident.graph import is_its_alert, its_alert_node, run_incident_graph
from aiops_its.agent.tools import ToolResult
from aiops_its.alerts.domain import AlertRecord
from aiops_its.rca.evidence import EvidenceBundle, EvidenceItem
from aiops_its.rca.schemas import RcaAnalysisResult
from aiops_its.rca.trace import TraceEventKind, TraceRecorder

POWER_OUTAGE_UPSTREAM = {
    "node_id": "CAM-01",
    "suspected_root": {"node_id": "CB-01", "reason": "mains lost, UPS exhausted"},
    "root_kind": "cabinet",
    "remote_remediation_applicable": False,
    "healthy_upstream": ["FIBER-NTS-01"],
    "recommended_action": {"tool": "its_create_field_work_order", "node_id": "CB-01", "category": "power"},
    "blast_radius": {"devices": ["CAM-01", "CAM-02", "IOT-01"]},
}

CAMERA_HANG_UPSTREAM = {
    "node_id": "CAM-02",
    "suspected_root": {"node_id": "CAM-02", "reason": "device unreachable"},
    "root_kind": "device",
    "remote_remediation_applicable": True,
    "healthy_upstream": ["SW-01", "CB-01", "FIBER-NTS-01"],
    "recommended_action": {
        "tool": "its_reset_poe_port",
        "device_id": "CAM-02",
        "switch_id": "SW-01",
        "switch_port": "2",
    },
    "blast_radius": {"devices": ["CAM-02"]},
}


def _topology_item(node_id: str = "CAM-01") -> EvidenceItem:
    return EvidenceItem(
        id=f"ev-topology-nga-tu-so-{node_id}",
        type="TOPOLOGY",
        query_template_id="its_topology_context",
        parameters={"node_id": node_id},
        time_range={},
        checksum="topology",
        redacted_excerpt="MOST UPSTREAM OBSERVED FAILURE: CB-01",
    )


class ItsRegistry:
    """Records calls; answers the upstream tool with a scripted verdict."""

    def __init__(self, upstream: dict | None = None, *, names=("locate_its_upstream_failure", "search_runbooks")):
        self.upstream = upstream or POWER_OUTAGE_UPSTREAM
        self.names = set(names)
        self.calls: list[tuple[str, dict]] = []

    def get(self, name):
        return object() if name in self.names else None

    async def execute(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if name == "locate_its_upstream_failure":
            return ToolResult(
                status="success",
                summary="Most upstream failure for CAM-01: CB-01.",
                data=self.upstream,
                evidence_items=[_topology_item(kwargs["node_id"])],
            )
        return ToolResult(status="empty", summary="no runbook")


class Collector:
    def __init__(self):
        self.service_registry = None

    async def collect(self, alert):
        return EvidenceBundle(alert_id=alert.id, window={}, items=[_topology_item()])


class Provider:
    async def analyze(self, alert, bundle, feedback=None):
        return RcaAnalysisResult.model_validate(
            {
                "summary": "Cabinet CB-01 lost mains power.",
                "root_causes": [
                    {
                        "rank": 1,
                        "title": "CB-01 power loss",
                        "explanation": "Topology shows CB-01 upstream of CAM-01.",
                        "confidence": 0.9,
                        "evidence_ids": ["ev-topology-nga-tu-so-CAM-01"],
                    }
                ],
                "suggested_actions": [],
                "missing_data": [],
                "overall_confidence": 0.9,
            }
        )


def _alert(name="ITSCameraOffline", service="CAM-01", **labels) -> AlertRecord:
    return AlertRecord.raise_alert(
        fingerprint=f"fp-{name}-{service}",
        alert_name=name,
        service=service,
        environment="development",
        severity="critical",
        starts_at=datetime(2026, 9, 29, 8, tzinfo=timezone.utc),
        labels=labels,
    )


# -- incident graph ---------------------------------------------------------


@pytest.mark.parametrize(
    ("alert", "expected"),
    [
        (_alert(domain="its"), True),
        (_alert(name="CameraDown", subsystem="ITS"), True),
        (_alert(name="ITSCabinetPowerFailure", service="CB-01"), True),
        (_alert(name="HighErrorRate", service="checkout"), False),
    ],
)
def test_its_alert_detection(alert, expected):
    assert is_its_alert(alert) is expected


def test_its_alert_node_prefers_topology_labels():
    assert its_alert_node(_alert(service="its-traffic", device_id="CAM-02", cabinet_id="CB-01")) == "CAM-02"
    assert its_alert_node(_alert(name="ITSCabinetPowerFailure", service="CB-01")) == "CB-01"
    assert its_alert_node(_alert(name="ITSCollectorDown", service="its-collector", domain="its")) is None


async def test_incident_graph_skips_topology_trace_for_non_field_its_alerts():
    registry = ItsRegistry()

    await run_incident_graph(
        _alert(name="ITSCollectorDown", service="its-collector", domain="its"), Collector(), Provider(), tool_registry=registry
    )

    assert [name for name, _ in registry.calls] == ["search_runbooks"]


async def test_incident_graph_traces_topology_to_patient_zero_before_runbooks():
    registry = ItsRegistry()
    recorder = TraceRecorder()

    result = await run_incident_graph(
        _alert(domain="its", device_id="CAM-01"),
        Collector(),
        Provider(),
        tool_registry=registry,
        trace_recorder=recorder,
    )

    assert result["status"] == "completed"
    assert [name for name, _ in registry.calls] == ["locate_its_upstream_failure", "search_runbooks"]
    assert registry.calls[0][1] == {"node_id": "CAM-01"}
    # The runbook search targets Patient-0 (the cabinet), not the symptom camera.
    assert registry.calls[1][1]["query"].startswith("ITSCabinetPowerFailure")
    assert result["its_upstream"]["suspected_root"]["node_id"] == "CB-01"
    assert any("Patient-0 is CB-01" in thought and "only a symptom" in thought for thought in result["agent_thoughts"])
    assert "locate_its_upstream_failure" in [finding["agent"] for finding in result["findings"]]
    first_action = next(event for event in recorder.events if event.kind == TraceEventKind.TOOL_ACTION)
    assert first_action.tool == "locate_its_upstream_failure"


async def test_incident_graph_keeps_generic_alerts_on_runbook_path():
    registry = ItsRegistry()

    await run_incident_graph(_alert(name="HighErrorRate", service="checkout"), Collector(), Provider(), tool_registry=registry)

    assert [name for name, _ in registry.calls] == ["search_runbooks"]
    assert registry.calls[0][1]["query"] == "HighErrorRate checkout"


async def test_incident_graph_falls_back_to_runbooks_without_the_its_tool():
    registry = ItsRegistry(names=("search_runbooks",))

    result = await run_incident_graph(_alert(domain="its"), Collector(), Provider(), tool_registry=registry)

    assert [name for name, _ in registry.calls] == ["search_runbooks"]
    assert result["status"] == "completed"


# -- chat routing -----------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Tại sao CAM-02 chết?", True),
        ("Nhiệt độ tủ CB-01 bao nhiêu?", True),
        ("Ngã tư Sở có camera nào mất điện không?", True),
        ("bitrate camera giảm", True),
        ("switch SW-02 còn sống không", True),
        ("ITSCabinetPowerFailure là gì?", True),
        ("Cảm ơn bạn", False),
        ("Từ hôm qua pod checkout restart liên tục", False),
        ("Xin chào", False),
    ],
)
def test_its_request_detection(message, expected):
    assert chat_graph.is_its_request(message) is expected


def test_its_requests_require_live_evidence():
    assert chat_graph.request_requires_evidence("Tại sao CAM-02 chết?") is True


_TOOLS = [
    {"type": "function", "function": {"name": name}}
    for name in (
        "query_prometheus_metric",
        "inspect_kubernetes_workloads",
        "inspect_active_alerts",
        "search_runbooks",
        "inspect_its_field_state",
        "locate_its_upstream_failure",
        "compute_its_blast_radius",
        "query_its_metric_history",
        "list_its_incidents",
        "its_reset_poe_port",
    )
]


@pytest.mark.parametrize(
    ("message", "expected_name"),
    [
        ("Tại sao CAM-02 chết?", "locate_its_upstream_failure"),
        ("Why is SW-01 down?", "locate_its_upstream_failure"),
        ("Nhiệt độ tủ ở ngã tư Sở thế nào?", "inspect_its_field_state"),
        ("Camera nào đang mất điện?", "inspect_its_field_state"),
        ("Nếu CB-01 mất điện thì ảnh hưởng những gì?", "compute_its_blast_radius"),
        ("Lịch sử bitrate CAM-01", "query_its_metric_history"),
        ("Có sự cố camera nào đang mở?", "list_its_incidents"),
        ("Restart pod checkout", "inspect_kubernetes_workloads"),
    ],
)
def test_its_requests_select_field_tools_not_kubernetes(message, expected_name):
    selected = chat_graph.select_evidence_tools(message, _TOOLS)
    assert [tool["function"]["name"] for tool in selected] == [expected_name]


class RecordingSink:
    def __init__(self):
        self.events = []

    def emit(self, event_type, payload):
        self.events.append(SimpleNamespace(type=event_type, payload=payload))


class ChatItsRegistry:
    def __init__(self, upstream):
        self.upstream = upstream
        self.executed = []
        self.tools = {
            "locate_its_upstream_failure": SimpleNamespace(mode="read"),
            "inspect_its_field_state": SimpleNamespace(mode="read"),
            "its_reset_poe_port": SimpleNamespace(mode="write"),
        }

    def get(self, name):
        return self.tools.get(name)

    def to_llm_tools(self):
        return [{"type": "function", "function": {"name": name}} for name in self.tools]

    async def execute(self, name, **kwargs):
        self.executed.append((name, kwargs))
        if name == "its_reset_poe_port":
            return ToolResult(
                status="awaiting_approval",
                summary="Approval required",
                data={"action_id": "act-1", "state": "awaiting_approval", "name": name},
            )
        return ToolResult(status="success", summary="verdict", data=self.upstream)


def _locate(node_id):
    return ChatDecision(
        kind="call_tool",
        message="Truy vết topology.",
        tool_calls=[ChatToolCall(id="c1", name="locate_its_upstream_failure", arguments={"node_id": node_id})],
    )


async def test_chat_offers_poe_reset_when_device_itself_hung():
    sink = RecordingSink()
    registry = ChatItsRegistry(CAMERA_HANG_UPSTREAM)
    provider = FakeChatModelProvider([_locate("CAM-02")], answer="Tủ và switch vẫn tốt, nghi treo PoE.")

    await run_chat_graph(
        "Tại sao CAM-02 chết?", [], provider, registry, sink, run_id="00000000-0000-0000-0000-0000000000a1"
    )

    assert [name for name, _ in registry.executed] == ["locate_its_upstream_failure", "its_reset_poe_port"]
    proposal_args = registry.executed[1][1]
    assert proposal_args["device_id"] == "CAM-02"
    assert "SW-01, CB-01, FIBER-NTS-01" in proposal_args["reason"]
    proposed = [event for event in sink.events if event.type == "action_proposed"]
    assert proposed and proposed[0].payload["action_id"] == "act-1"
    narration = [event.payload["content"] for event in sink.events if event.type == "agent_message"]
    assert any("reset cổng 2 của switch SW-01" in text for text in narration)
    answer = "".join(event.payload["content"] for event in sink.events if event.type == "answer_delta")
    assert answer == "Tủ và switch vẫn tốt, nghi treo PoE."


async def test_chat_does_not_offer_device_action_for_upstream_fault():
    sink = RecordingSink()
    registry = ChatItsRegistry(POWER_OUTAGE_UPSTREAM)
    provider = FakeChatModelProvider(
        [_locate("CAM-01"), ChatDecision(kind="respond", message="")],
        answer="Tủ CB-01 mất điện; CAM-01 chỉ là triệu chứng.",
    )

    await run_chat_graph(
        "Tại sao CAM-01 chết?", [], provider, registry, sink, run_id="00000000-0000-0000-0000-0000000000a2"
    )

    assert [name for name, _ in registry.executed] == ["locate_its_upstream_failure"]
    assert not any(event.type == "action_proposed" for event in sink.events)
