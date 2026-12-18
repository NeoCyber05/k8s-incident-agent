"""Unit tests for target-scoped telemetry, Kubernetes tools, and action proposal tools."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock
from pydantic import AnyHttpUrl
import pytest

from k8s_incident_agent.agent.tools.kubernetes import (
    InspectKubernetesEventsArgs,
    InspectKubernetesEventsTool,
    InspectKubernetesServiceArgs,
    InspectKubernetesServiceTool,
    InspectKubernetesWorkloadsArgs,
    InspectKubernetesWorkloadsTool,
)
from k8s_incident_agent.agent.tools.target_telemetry import (
    QueryTargetLogsArgs,
    QueryTargetLogsTool,
    QueryTargetMetricsArgs,
    QueryTargetMetricsTool,
    QueryTargetTracesArgs,
    QueryTargetTracesTool,
)
from k8s_incident_agent.agent.tools.targets import (
    InspectTargetHealthTool,
    ListOperationalTargetsTool,
)
from k8s_incident_agent.agent.tools.actions import (
    ActionProposalTool,
    ScaleProposalArgs,
    build_action_proposal_tools,
)
from k8s_incident_agent.targets.models import (
    OperationalTargetContext,
    TargetEndpoint,
    TargetWorkloadSummary,
    TelemetrySourceRef,
)
from k8s_incident_agent.targets.telemetry import TargetTelemetryClient


@pytest.fixture
def target_context() -> OperationalTargetContext:
    return OperationalTargetContext(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        cluster="kind-kind",
        namespace="test-hotel-reservation",
        frontend_url=AnyHttpUrl("http://127.0.0.1:32010"),
        telemetry_source_id="aiopslab-cluster",
        service_ids=("frontend", "profile", "search"),
        observed_state="READY",
        observed_at=datetime.now(timezone.utc),
        target_generation="generation-7",
        allowed_operations=frozenset({"inspect", "start_scenario", "recover"}),
        workloads=(TargetWorkloadSummary(name="frontend", ready=True),),
        endpoints=(TargetEndpoint(name="frontend", port=5000, gateway_port=32010, ready=True),),
    )


def test_tool_schema_has_no_cluster_or_namespace_override():
    metric_schema = QueryTargetMetricsArgs.model_json_schema()
    assert "cluster" not in metric_schema["properties"]
    assert "namespace" not in metric_schema["properties"]

    log_schema = QueryTargetLogsArgs.model_json_schema()
    assert "cluster" not in log_schema["properties"]
    assert "namespace" not in log_schema["properties"]

    trace_schema = QueryTargetTracesArgs.model_json_schema()
    assert "cluster" not in trace_schema["properties"]
    assert "namespace" not in trace_schema["properties"]

    k8s_workload_schema = InspectKubernetesWorkloadsArgs.model_json_schema()
    assert "cluster" not in k8s_workload_schema["properties"]
    assert "namespace" not in k8s_workload_schema["properties"]

    k8s_events_schema = InspectKubernetesEventsArgs.model_json_schema()
    assert "cluster" not in k8s_events_schema["properties"]
    assert "namespace" not in k8s_events_schema["properties"]

    k8s_svc_schema = InspectKubernetesServiceArgs.model_json_schema()
    assert "cluster" not in k8s_svc_schema["properties"]
    assert "namespace" not in k8s_svc_schema["properties"]

    scale_schema = ScaleProposalArgs.model_json_schema()
    assert "cluster" not in scale_schema["properties"]
    assert "namespace" not in scale_schema["properties"]


@pytest.mark.asyncio
async def test_metric_tool_uses_context_source_and_namespace(target_context):
    client = TargetTelemetryClient(
        source=TelemetrySourceRef(
            source_id="aiopslab-cluster",
            prometheus_url=AnyHttpUrl("http://localhost:9090"),
            loki_url=AnyHttpUrl("http://localhost:3100"),
            alertmanager_url=AnyHttpUrl("http://localhost:9093"),
        )
    )
    tool = QueryTargetMetricsTool(context=target_context, client=client)
    result = await tool.execute(
        signal="errors",
        start="2026-09-14T00:00:00Z",
        end="2026-09-14T00:05:00Z",
    )

    assert len(client.calls) == 1
    assert client.calls[0].source_id == "aiopslab-cluster"
    assert client.calls[0].labels["namespace"] == "test-hotel-reservation"
    assert result.data["target_id"] == "hotel-reservation"
    assert result.data["namespace"] == "test-hotel-reservation"


@pytest.mark.asyncio
async def test_logs_tool_enforces_service_allowlist(target_context):
    client = TargetTelemetryClient(
        source=TelemetrySourceRef(
            source_id="aiopslab-cluster",
            prometheus_url=AnyHttpUrl("http://localhost:9090"),
            loki_url=AnyHttpUrl("http://localhost:3100"),
            alertmanager_url=AnyHttpUrl("http://localhost:9093"),
        )
    )
    tool = QueryTargetLogsTool(context=target_context, client=client)

    # Allowed service
    res_ok = await tool.execute(service="frontend")
    assert res_ok.status in {"success", "empty"}
    assert client.calls[0].labels["namespace"] == "test-hotel-reservation"
    assert client.calls[0].labels["app"] == "frontend"

    # Forbidden service
    res_err = await tool.execute(service="malicious-service")
    assert res_err.status == "error"
    assert res_err.error == "ServiceNotInTarget"


@pytest.mark.asyncio
async def test_kubernetes_tools_inject_context_namespace(target_context):
    mock_runner = AsyncMock()
    mock_runner.inspect_kubernetes_workloads.return_value = {"items": [{"name": "frontend"}]}
    mock_runner.inspect_kubernetes_events.return_value = {"items": []}
    mock_runner.inspect_kubernetes_service.return_value = {"service": {"name": "frontend"}}

    workload_tool = InspectKubernetesWorkloadsTool(mock_runner, context=target_context)
    event_tool = InspectKubernetesEventsTool(mock_runner, context=target_context)
    svc_tool = InspectKubernetesServiceTool(mock_runner, context=target_context)

    res1 = await workload_tool.execute()
    assert res1.data["namespace"] == "test-hotel-reservation"
    assert res1.data["cluster"] == "kind-kind"

    res2 = await event_tool.execute()
    assert res2.data["namespace"] == "test-hotel-reservation"

    res3 = await svc_tool.execute(name="frontend")
    assert res3.status == "success"


@pytest.mark.asyncio
async def test_action_proposal_tool_binds_target_generation(target_context):
    mock_action_service = AsyncMock()
    mock_proposal = AsyncMock()
    mock_proposal.id = "act_12345"
    mock_proposal.state.value = "awaiting_approval"
    mock_proposal.fingerprint = "abc123sha"
    mock_proposal.action_name = "scale_workload"
    mock_action_service.propose.return_value = mock_proposal

    tools = build_action_proposal_tools(mock_action_service, context=target_context)
    scale_tool = next(t for t in tools if t.name == "scale_workload")

    result = await scale_tool.execute(workload="frontend", replicas=3, reason="Traffic spike")

    assert result.status == "awaiting_approval"
    assert result.data["action_id"] == "act_12345"
    call_kwargs = mock_action_service.propose.call_args.kwargs
    assert call_kwargs["target"].namespace == "test-hotel-reservation"
    assert call_kwargs["preconditions"]["target_generation"] == "generation-7"
