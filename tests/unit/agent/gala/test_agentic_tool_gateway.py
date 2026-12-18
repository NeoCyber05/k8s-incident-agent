"""Investigator agents may only use read tools on in-scope services."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from k8s_incident_agent.agent.gala.agentic.schemas import AgentToolCall
from k8s_incident_agent.agent.gala.agentic.tool_gateway import INSPECT_BUNDLE_TOOL, ScopedToolGateway
from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult
from tests.unit.agent.gala.agentic_helpers import (
    EchoLogsTool,
    ScaleTool,
    SlowTool,
    bundle_builder,
    chain_graph,
    key,
    registry,
)

FOCUS = key("frontend")


class NodeArgs(BaseModel):
    node_id: str


class NodeTool(AgentTool):
    name = "inspect_its_topology"
    description = "Inspect a topology node."
    args_schema = NodeArgs

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append(kwargs)
        return ToolResult(status="success", summary="node ok")


class OptionalServiceArgs(BaseModel):
    service: str | None = None
    environment: str = "prod"


class OptionalServiceTool(AgentTool):
    name = "query_target_logs"
    description = "Logs, service optional."
    args_schema = OptionalServiceArgs

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, **kwargs: Any) -> ToolResult:
        self.calls.append(kwargs)
        return ToolResult(status="success", summary="logs ok")


def _gateway(*tools, timeout: float = 5.0, allowed=None, builder=None, graph="chain") -> ScopedToolGateway:
    graph = chain_graph() if graph == "chain" else graph
    kwargs = {} if allowed is None else {"allowed_tools": allowed}
    return ScopedToolGateway(
        registry(*tools),
        environment="benchmark",
        graph=graph,
        bundle_builder=builder or bundle_builder(chain_graph()),
        timeout_seconds=timeout,
        **kwargs,
    )


async def test_in_scope_call_runs_with_environment_pinned() -> None:
    logs = EchoLogsTool()
    result = await _gateway(logs).execute(
        AgentToolCall(name="query_loki_logs", args={"service": "geo", "environment": "prod"}),
        focus=FOCUS, scope={"frontend", "geo"},
    )
    assert result.status == "success"
    assert logs.calls == [{"service": "geo", "environment": "benchmark"}]
    assert [item.id for item in result.evidence_items] == ["ev-log-geo"]


async def test_out_of_scope_service_is_rejected() -> None:
    logs = EchoLogsTool()
    result = await _gateway(logs).execute(
        AgentToolCall(name="query_loki_logs", args={"service": "payments"}),
        focus=FOCUS, scope={"frontend", "geo"},
    )
    assert result.status == "error"
    assert "outside the investigation scope" in result.summary
    assert logs.calls == []


async def test_write_tool_is_never_exposed() -> None:
    gateway = _gateway(ScaleTool(), allowed=("scale_workload",))
    result = await gateway.execute(
        AgentToolCall(name="scale_workload", args={"service": "geo"}), focus=FOCUS, scope={"geo"}
    )
    assert result.status == "error"
    assert "scale_workload" not in [tool["name"] for tool in gateway.describe()]


async def test_unknown_tool_is_rejected() -> None:
    result = await _gateway().execute(AgentToolCall(name="rm_rf", args={}), focus=FOCUS, scope={"geo"})
    assert result.status == "error"
    assert "not available" in result.summary


async def test_tool_timeout_becomes_error_observation() -> None:
    result = await _gateway(SlowTool(), timeout=0.01).execute(
        AgentToolCall(name="query_traces", args={"service": "geo"}), focus=FOCUS, scope={"geo"}
    )
    assert result.status == "error"
    assert "timed out" in result.summary


async def test_inspect_service_bundle_returns_neighbor_bundle() -> None:
    result = await _gateway().execute(
        AgentToolCall(name=INSPECT_BUNDLE_TOOL, args={"service": "geo"}), focus=FOCUS, scope={"frontend", "geo"}
    )
    assert result.status == "success"
    assert result.data["service"] == "geo"
    assert "evidence_ids" in result.data


async def test_inspect_service_bundle_respects_scope() -> None:
    result = await _gateway().execute(
        AgentToolCall(name=INSPECT_BUNDLE_TOOL, args={"service": "gateway"}), focus=FOCUS, scope={"geo"}
    )
    assert result.status == "error"


def test_describe_lists_local_and_registered_read_tools() -> None:
    names = [tool["name"] for tool in _gateway(EchoLogsTool()).describe()]
    assert names == [INSPECT_BUNDLE_TOOL, "query_loki_logs"]


async def test_out_of_scope_node_id_is_rejected() -> None:
    tool = NodeTool()
    result = await _gateway(tool).execute(
        AgentToolCall(name="inspect_its_topology", args={"node_id": "payments"}),
        focus=FOCUS,
        scope={"frontend", "geo"},
    )
    assert result.status == "error"
    assert "outside the investigation scope" in result.summary
    assert tool.calls == []


async def test_non_string_service_is_an_error_result_not_an_exception() -> None:
    logs = EchoLogsTool()
    result = await _gateway(logs).execute(
        AgentToolCall(name="query_loki_logs", args={"service": ["geo", "payments"]}),
        focus=FOCUS,
        scope={"frontend", "geo"},
    )
    assert result.status == "error"
    assert "outside the investigation scope" in result.summary
    assert logs.calls == []


async def test_explicit_none_service_is_rejected() -> None:
    logs = EchoLogsTool()
    result = await _gateway(logs).execute(
        AgentToolCall(name="query_loki_logs", args={"service": None}),
        focus=FOCUS,
        scope={"frontend", "geo"},
    )
    assert result.status == "error"
    assert logs.calls == []


async def test_omitted_optional_service_defaults_to_focus() -> None:
    tool = OptionalServiceTool()
    result = await _gateway(tool).execute(
        AgentToolCall(name="query_target_logs", args={}), focus=FOCUS, scope={"frontend"}
    )
    assert result.status == "success"
    assert tool.calls == [{"service": "frontend", "environment": "benchmark"}]


def test_describe_does_not_advertise_pinned_environment() -> None:
    catalog = {tool["name"]: tool for tool in _gateway(EchoLogsTool()).describe()}
    assert "environment" not in catalog["query_loki_logs"]["parameters"]
    assert "service" in catalog["query_loki_logs"]["parameters"]


async def test_bundle_builder_failure_becomes_error_result() -> None:
    def broken(_service):
        raise RuntimeError("bundle exploded")

    result = await _gateway(builder=broken).execute(
        AgentToolCall(name=INSPECT_BUNDLE_TOOL, args={"service": "geo"}), focus=FOCUS, scope={"frontend", "geo"}
    )
    assert result.status == "error"
    assert result.error == "ToolGatewayError"


async def test_inspect_bundle_resolves_focus_outside_graph() -> None:
    result = await _gateway(graph=None).execute(
        AgentToolCall(name=INSPECT_BUNDLE_TOOL, args={"service": "frontend"}), focus=FOCUS, scope={"frontend"}
    )
    assert result.status == "success"
    assert result.data["service"] == "frontend"
