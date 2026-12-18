"""Unit tests for extended K8s executor, agent tools, and K8s observability BFF API."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from k8s_incident_agent.actions.executors.kubernetes import (
    KubernetesActionExecutor,
    _parse_cpu_millicores,
    _parse_memory_mib,
)
from k8s_incident_agent.agent.tools import build_default_tool_registry
from k8s_incident_agent.agent.tools.kubernetes import (
    InspectKubernetesNodesTool,
    InspectKubernetesPodLogsTool,
    InspectKubernetesPodsTool,
)
from k8s_incident_agent.bff.k8s_api import build_trace_waterfall, k8s_router
from k8s_incident_agent.telemetry.tempo import SpanSummary


def test_k8s_quantity_parsers():
    assert _parse_cpu_millicores("500m") == 500.0
    assert _parse_cpu_millicores("2") == 2000.0
    assert _parse_cpu_millicores("250000000n") == 250.0
    assert _parse_memory_mib("512Mi") == 512.0
    assert _parse_memory_mib("2Gi") == 2048.0
    assert _parse_memory_mib("1024Ki") == 1.0


@pytest.mark.asyncio
async def test_kubernetes_executor_inspect_pods_nodes_workloads_and_logs():
    now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    fake_apps = AsyncMock()
    fake_apps.list_namespaced_deployment.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                metadata=SimpleNamespace(
                    name="frontend", namespace="test-hotel", uid="uid-1", resource_version="10", generation=2, creation_timestamp=now
                ),
                spec=SimpleNamespace(
                    replicas=2,
                    template=SimpleNamespace(spec=SimpleNamespace(containers=[SimpleNamespace(image="hotel/frontend:v1")])),
                ),
                status=SimpleNamespace(ready_replicas=2, available_replicas=2, updated_replicas=2),
            )
        ]
    )
    fake_apps.list_namespaced_stateful_set.return_value = SimpleNamespace(items=[])
    fake_apps.list_namespaced_daemon_set.return_value = SimpleNamespace(items=[])

    fake_core = AsyncMock()
    fake_core.list_namespaced_pod.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                metadata=SimpleNamespace(name="frontend-abc12345-xyz12", namespace="test-hotel"),
                spec=SimpleNamespace(
                    node_name="kind-worker",
                    containers=[
                        SimpleNamespace(
                            resources=SimpleNamespace(
                                requests={"cpu": "250m", "memory": "256Mi"},
                                limits={"cpu": "500m", "memory": "512Mi"},
                            )
                        )
                    ],
                ),
                status=SimpleNamespace(
                    phase="Running",
                    pod_ip="10.244.0.15",
                    qos_class="Burstable",
                    start_time=now,
                    reason=None,
                    container_statuses=[
                        SimpleNamespace(
                            name="frontend",
                            image="hotel/frontend:v1",
                            ready=True,
                            restart_count=1,
                            state=SimpleNamespace(running=SimpleNamespace(started_at=now), waiting=None, terminated=None),
                        )
                    ],
                ),
            )
        ]
    )
    fake_core.list_node.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(
                metadata=SimpleNamespace(name="kind-worker", labels={"node-role.kubernetes.io/worker": ""}),
                status=SimpleNamespace(
                    conditions=[SimpleNamespace(type="Ready", status="True"), SimpleNamespace(type="MemoryPressure", status="False")],
                    capacity={"cpu": "4", "memory": "8Gi", "pods": "110"},
                    allocatable={"cpu": "3800m", "memory": "7680Mi", "pods": "110"},
                    node_info=SimpleNamespace(kubelet_version="v1.29.2", os_image="Ubuntu 22.04"),
                ),
            )
        ]
    )
    fake_core.read_namespaced_pod_log.return_value = "line-1\nline-2\nERROR timeout"

    executor = KubernetesActionExecutor(apps_api=fake_apps, core_api=fake_core)

    workloads = await executor.inspect_workloads(namespace="test-hotel", limit=10)
    assert len(workloads["items"]) == 1
    assert workloads["items"][0]["name"] == "frontend"
    assert workloads["items"][0]["images"] == ["hotel/frontend:v1"]

    pods = await executor.inspect_pods(namespace="test-hotel", limit=10)
    assert len(pods["items"]) == 1
    assert pods["items"][0]["ready"] is True
    assert pods["items"][0]["cpu_request_m"] == 250.0
    assert pods["items"][0]["memory_request_mi"] == 256.0

    nodes = await executor.inspect_nodes(limit=10)
    assert len(nodes["items"]) == 1
    assert nodes["items"][0]["ready"] is True
    assert nodes["items"][0]["cpu_allocatable_cores"] == 3.8
    assert nodes["items"][0]["memory_allocatable_mi"] == 7680.0

    logs = await executor.inspect_pod_logs(namespace="test-hotel", pod_name="frontend-abc12345-xyz12", tail_lines=10)
    assert logs["lines"] == ["line-1", "line-2", "ERROR timeout"]


@pytest.mark.asyncio
async def test_new_kubernetes_agent_tools_and_registry():
    runner = AsyncMock()
    runner.inspect_kubernetes_pods.return_value = {
        "items": [{"name": "geo-1", "ready": False, "restarts": 4, "reason": "CrashLoopBackOff"}]
    }
    runner.inspect_kubernetes_nodes.return_value = {
        "items": [{"name": "kind-control-plane", "ready": True, "roles": ["control-plane"]}]
    }
    runner.inspect_kubernetes_pod_logs.return_value = {
        "pod_name": "geo-1",
        "namespace": "test-hotel",
        "lines": ["panic: db connection refused"],
    }

    registry = build_default_tool_registry(runner_client=runner)
    for name in ("inspect_kubernetes_pods", "inspect_kubernetes_nodes", "inspect_kubernetes_pod_logs"):
        assert registry.get(name) is not None

    pods_res = await InspectKubernetesPodsTool(runner, namespace="test-hotel").execute()
    assert pods_res.status == "success"
    assert "1 not ready" in pods_res.summary

    nodes_res = await InspectKubernetesNodesTool(runner).execute()
    assert nodes_res.status == "success"
    assert "1 Ready" in nodes_res.summary

    logs_res = await InspectKubernetesPodLogsTool(runner, namespace="test-hotel").execute(pod_name="geo-1")
    assert logs_res.status == "success"
    assert logs_res.data["lines"] == ["panic: db connection refused"]


def test_build_trace_waterfall_hierarchy_self_time_and_critical_path():
    t0 = datetime(2026, 12, 7, 10, 0, 0, tzinfo=timezone.utc)
    spans = [
        SpanSummary("a" * 32, "1" * 16, None, "frontend", "GET /hotels", 240.0, True, "HTTP 500", t0, "server"),
        SpanSummary("a" * 32, "2" * 16, "1" * 16, "search", "SearchHotels", 40.0, False, "", t0 + timedelta(milliseconds=10), "client"),
        SpanSummary("a" * 32, "3" * 16, "1" * 16, "geo", "Nearby", 180.0, True, "timeout", t0 + timedelta(milliseconds=50), "client"),
        SpanSummary("a" * 32, "4" * 16, "3" * 16, "mongodb-geo", "find", 150.0, True, "connection reset", t0 + timedelta(milliseconds=65), "internal"),
    ]
    wf = build_trace_waterfall(spans)
    assert wf is not None
    assert wf["span_count"] == 4
    assert wf["error_count"] == 3
    assert wf["root_service"] == "frontend"
    assert wf["duration_ms"] == 240.0
    by_op = {row["operation"]: row for row in wf["spans"]}
    assert by_op["GET /hotels"]["depth"] == 0
    assert by_op["GET /hotels"]["self_time_ms"] == 20.0
    assert by_op["GET /hotels"]["critical_path"] is True
    assert by_op["Nearby"]["critical_path"] is True
    assert by_op["find"]["critical_path"] is True
    assert by_op["SearchHotels"]["critical_path"] is False
    assert by_op["find"]["depth"] == 2
    assert by_op["find"]["start_offset_ms"] == 65.0


def test_k8s_api_cluster_overview_and_workloads_endpoints():
    app = FastAPI()
    app.include_router(k8s_router)

    fake_runner = AsyncMock()
    fake_runner.inspect_kubernetes_nodes.return_value = {
        "items": [
            {
                "name": "kind-worker",
                "ready": True,
                "roles": ["worker"],
                "kubelet_version": "v1.29.2",
                "cpu_allocatable_cores": 4.0,
                "memory_allocatable_mi": 8192.0,
                "pods_allocatable": 110,
                "pressure": [],
            }
        ]
    }
    fake_runner.inspect_kubernetes_pods.return_value = {
        "items": [
            {
                "name": "frontend-abc12345-xyz12",
                "namespace": "test-hotel-reservation",
                "phase": "Running",
                "ready": True,
                "ready_containers": 1,
                "total_containers": 1,
                "restarts": 0,
                "reason": None,
                "node_name": "kind-worker",
                "cpu_request_m": 250.0,
                "memory_request_mi": 256.0,
                "containers": [],
            },
            {
                "name": "geo-abc12345-xyz13",
                "namespace": "test-hotel-reservation",
                "phase": "Running",
                "ready": False,
                "ready_containers": 0,
                "total_containers": 1,
                "restarts": 5,
                "reason": "CrashLoopBackOff",
                "node_name": "kind-worker",
                "cpu_request_m": 200.0,
                "memory_request_mi": 128.0,
                "containers": [],
            },
        ]
    }
    fake_runner.inspect_kubernetes_workloads.return_value = {
        "items": [
            {
                "kind": "Deployment",
                "name": "frontend",
                "namespace": "test-hotel-reservation",
                "replicas": 1,
                "ready_replicas": 1,
                "available_replicas": 1,
                "images": ["hotel/frontend:v1"],
            },
            {
                "kind": "Deployment",
                "name": "geo",
                "namespace": "test-hotel-reservation",
                "replicas": 1,
                "ready_replicas": 0,
                "available_replicas": 0,
                "images": ["hotel/geo:v1"],
            },
        ]
    }
    fake_runner.inspect_kubernetes_events.return_value = {
        "items": [
            {
                "type": "Warning",
                "reason": "BackOff",
                "message": "Back-off restarting failed container",
                "name": "geo.evt1",
                "namespace": "test-hotel-reservation",
                "involved_kind": "Pod",
                "involved_name": "geo-abc12345-xyz13",
                "count": 5,
                "last_timestamp": "2026-12-07T10:00:00+00:00",
            }
        ]
    }
    app.state.action_runner_client = fake_runner

    with patch("k8s_incident_agent.bff.k8s_api.query_prometheus_instant", new=AsyncMock(return_value=None)):
        client = TestClient(app)
        overview = client.get("/api/v1/k8s/cluster/overview")
        assert overview.status_code == 200
        body = overview.json()
        assert body["summary"]["nodes_ready"] == 1
        assert body["summary"]["pods_running"] == 1
        assert body["summary"]["pods_crashloop"] == 1
        assert body["summary"]["total_restarts"] == 5
        assert body["summary"]["warning_events_count"] == 1
        assert body["pod_health"]["top_restarting"][0]["name"] == "geo-abc12345-xyz13"

        workloads = client.get("/api/v1/k8s/workloads", params={"status": "failed"})
        assert workloads.status_code == 200
        w_body = workloads.json()
        assert len(w_body["workloads"]) == 1
        assert w_body["workloads"][0]["name"] == "geo"
