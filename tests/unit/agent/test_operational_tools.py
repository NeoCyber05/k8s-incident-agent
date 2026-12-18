from __future__ import annotations

import json

import pytest

from k8s_incident_agent.agent.chat.graph import select_evidence_tools
from k8s_incident_agent.agent.tools import build_default_tool_registry
from k8s_incident_agent.agent.tools.alerts import InspectActiveAlertsTool
from k8s_incident_agent.agent.tools.kubernetes import InspectKubernetesEventsTool
from k8s_incident_agent.agent.tools.traces import QueryTracesTool


class FakeRunner:
    async def inspect_kubernetes_workloads(self, **kwargs):
        return {
            "items": [
                {
                    "kind": "Deployment",
                    "name": "api",
                    "namespace": kwargs.get("namespace"),
                    "replicas": 3,
                    "token": "token-value",
                }
            ]
        }

    async def inspect_kubernetes_events(self, **kwargs):
        limit = int(kwargs.get("limit") or 20)
        return {
            "items": [
                {
                    "type": "Warning",
                    "reason": "BackOff",
                    "message": "container failed",
                    "name": f"api-{index}",
                    "token": "token-value",
                }
                for index in range(limit + 5)
            ]
        }

    async def inspect_kubernetes_service(self, **kwargs):
        return {
            "name": kwargs.get("name") or "api",
            "namespace": kwargs.get("namespace"),
            "ports": [{"port": 80, "targetPort": 8080}],
        }


class FakeAlerts:
    async def list_active(self, **kwargs):
        return {
            "items": [
                {"alertname": "HighErrorRate", "state": "firing", "service": "checkout"}
            ]
        }


class FakeTraces:
    async def search(self, **kwargs):
        return {
            "items": [
                {"trace_id": "abc", "duration_ms": 1400, "service": kwargs.get("service")}
            ]
        }


RUNNER = FakeRunner()
ALERTS = FakeAlerts()
TRACES = FakeTraces()


def test_default_registry_exposes_complete_read_surface():
    names = {
        tool.name
        for tool in build_default_tool_registry(
            runner_client=RUNNER, alert_client=ALERTS, trace_client=TRACES
        ).list_tools()
    }
    assert {
        "inspect_kubernetes_workloads",
        "inspect_kubernetes_events",
        "inspect_kubernetes_service",
        "inspect_active_alerts",
        "query_traces",
    } <= names


@pytest.mark.asyncio
async def test_kubernetes_events_are_bounded_and_redacted():
    result = await InspectKubernetesEventsTool(RUNNER).safe_execute(
        cluster="primary", namespace="payments", limit=20
    )
    assert result.status == "success"
    assert len(result.data["items"]) <= 20
    assert "token-value" not in json.dumps(result.as_dict())


@pytest.mark.asyncio
async def test_active_alerts_and_traces_omit_classification_fields():
    alerts = await InspectActiveAlertsTool(ALERTS).safe_execute(service="checkout")
    traces = await QueryTracesTool(TRACES).safe_execute(
        service="payment", duration_minutes=30
    )
    blob = json.dumps({"alerts": alerts.as_dict(), "traces": traces.as_dict()})
    assert alerts.status == "success"
    assert traces.status == "success"
    assert "execution_mode" not in blob
    assert "is_production" not in blob


@pytest.mark.parametrize(
    ("message", "name"),
    [
        ("Kiểm tra pod restart của checkout", "inspect_kubernetes_workloads"),
        ("Alert nào đang firing?", "inspect_active_alerts"),
        ("Tìm trace chậm của payment", "query_traces"),
    ],
)
def test_first_grounding_tool_matches_source(message, name):
    all_tools = [
        {"type": "function", "function": {"name": "query_prometheus_metric"}},
        {"type": "function", "function": {"name": "query_loki_logs"}},
        {"type": "function", "function": {"name": "search_runbooks"}},
        {"type": "function", "function": {"name": "inspect_lab_runs"}},
        {"type": "function", "function": {"name": "inspect_kubernetes_workloads"}},
        {"type": "function", "function": {"name": "inspect_kubernetes_events"}},
        {"type": "function", "function": {"name": "inspect_kubernetes_service"}},
        {"type": "function", "function": {"name": "inspect_active_alerts"}},
        {"type": "function", "function": {"name": "query_traces"}},
    ]
    assert [item["function"]["name"] for item in select_evidence_tools(message, all_tools)] == [
        name
    ]
