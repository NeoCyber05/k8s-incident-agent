from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from aiops_its.agent.tools import ToolResult
from aiops_its.agent.tools.its import LocateItsUpstreamFailureTool
from aiops_its.its.api import its_router
from aiops_its.platform_kernel.config import settings


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    app = FastAPI()
    app.include_router(its_router)
    return TestClient(app)


def test_assessment_returns_the_agent_upstream_verdict(client, monkeypatch):
    async def verdict(self, **kwargs):
        return ToolResult(
            status="success",
            summary="Most upstream failure for CAM-01: CB-01 (mains lost, UPS exhausted), affecting 3 device(s).",
            data={
                "node_id": kwargs["node_id"],
                "suspected_root": {"node_id": "CB-01", "reason": "mains lost, UPS exhausted"},
                "root_kind": "cabinet",
                "remote_remediation_applicable": False,
                "healthy_upstream": ["FIBER-NTS-01"],
                "recommended_action": {"tool": "its_create_field_work_order", "node_id": "CB-01"},
                "blast_radius": {"devices": ["CAM-01", "CAM-02", "IOT-01"]},
                "excerpt": "internal evidence text",
            },
        )

    monkeypatch.setattr(LocateItsUpstreamFailureTool, "execute", verdict)

    body = client.get("/api/v1/its/nodes/CAM-01/assessment").json()

    assert body["available"] is True
    assert body["suspected_root"] == {"node_id": "CB-01", "reason": "mains lost, UPS exhausted"}
    assert body["healthy_upstream"] == ["FIBER-NTS-01"]
    assert body["blast_radius"]["devices"] == ["CAM-01", "CAM-02", "IOT-01"]
    assert "excerpt" not in body


def test_assessment_reports_unavailable_telemetry(client, monkeypatch):
    async def unavailable(self, **kwargs):
        return ToolResult(status="error", summary="Live ITS field telemetry is unavailable.", error="FieldStateUnavailable")

    monkeypatch.setattr(LocateItsUpstreamFailureTool, "execute", unavailable)

    body = client.get("/api/v1/its/nodes/CAM-01/assessment").json()

    assert body["available"] is False
    assert body["suspected_root"] is None


@pytest.mark.parametrize("node_id", ["NOPE-1", "nga-tu-so"])
def test_assessment_rejects_unknown_nodes_and_sites(client, node_id):
    assert client.get(f"/api/v1/its/nodes/{node_id}/assessment").status_code == 404


def test_assessment_hidden_when_module_disabled(client, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    assert client.get("/api/v1/its/nodes/CAM-01/assessment").status_code == 404
