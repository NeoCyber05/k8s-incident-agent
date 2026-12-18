from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from k8s_incident_agent.actions.domain import TargetRef
from k8s_incident_agent.actions.executors.base import ExecutorRejected, ExecutorRequest
from k8s_incident_agent.actions.executors.kubernetes import KubernetesActionExecutor

TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)


class _UtcIso:
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, str) or not other:
            return False
        parsed = datetime.fromisoformat(other.replace("Z", "+00:00"))
        return parsed.tzinfo is not None


ANY_UTC_ISO = _UtcIso()


def make_executor_request(action_name, arguments=None, preconditions=None, **values):
    return ExecutorRequest(
        action_name=action_name,
        action_version=values.pop("action_version", "1"),
        target=values.pop("target", TARGET),
        arguments=dict(arguments or {}),
        preconditions=dict(preconditions or {}),
        **values,
    )


def _meta(**values):
    return SimpleNamespace(
        name=values.get("name", "api"),
        namespace=values.get("namespace", "payments"),
        uid=values.get("uid", "uid-1"),
        resource_version=values.get("resource_version", "91"),
        generation=values.get("generation", 3),
    )


@pytest.fixture
def fake_apps_api():
    api = SimpleNamespace()
    api.patch_namespaced_deployment = AsyncMock(
        return_value=SimpleNamespace(metadata=_meta(resource_version="92", generation=4))
    )
    api.patch_namespaced_deployment_scale = AsyncMock(
        return_value=SimpleNamespace(
            metadata=_meta(resource_version="92"),
            spec=SimpleNamespace(replicas=3),
        )
    )
    api.patch_namespaced_stateful_set = AsyncMock(
        return_value=SimpleNamespace(metadata=_meta(resource_version="92", generation=4))
    )
    return api


@pytest.fixture
def fake_core_api():
    api = SimpleNamespace()
    api.read_namespaced_pod = AsyncMock()
    api.delete_namespaced_pod = AsyncMock(return_value=SimpleNamespace(metadata=_meta(name="api-0")))
    api.patch_namespaced_service = AsyncMock(
        return_value=SimpleNamespace(metadata=_meta(resource_version="8"))
    )
    api.read_namespaced_service = AsyncMock(
        return_value=SimpleNamespace(
            metadata=_meta(resource_version="7"),
            spec=SimpleNamespace(ports=[SimpleNamespace(port=80, target_port=8080, name="http")]),
        )
    )
    api.patch_namespaced_config_map = AsyncMock(
        return_value=SimpleNamespace(metadata=_meta(resource_version="4"))
    )
    api.read_namespaced_config_map = AsyncMock(
        return_value=SimpleNamespace(metadata=_meta(resource_version="3"), data={"LOG_LEVEL": "info"})
    )
    return api


@pytest.mark.asyncio
async def test_restart_workload_patches_only_restart_annotation(fake_apps_api):
    executor = KubernetesActionExecutor(apps_api=fake_apps_api)
    result = await executor.execute(
        make_executor_request("restart_workload", arguments={"workload_kind": "Deployment"})
    )
    patch = fake_apps_api.patch_namespaced_deployment.call_args.kwargs["body"]
    assert patch == {
        "spec": {
            "template": {
                "metadata": {"annotations": {"aiops.its/restartedAt": ANY_UTC_ISO}}
            }
        }
    }
    assert result.changed is True


@pytest.mark.asyncio
async def test_scale_uses_resource_version_precondition(fake_apps_api):
    await KubernetesActionExecutor(apps_api=fake_apps_api).execute(
        make_executor_request(
            "scale_workload", {"replicas": 3}, preconditions={"resource_version": "91"}
        )
    )
    assert (
        fake_apps_api.patch_namespaced_deployment_scale.call_args.kwargs["body"]["metadata"][
            "resourceVersion"
        ]
        == "91"
    )


@pytest.mark.asyncio
async def test_delete_failed_pod_rejects_non_failed_phase(fake_core_api):
    fake_core_api.read_namespaced_pod.return_value = SimpleNamespace(
        metadata=_meta(name="api-0"),
        status=SimpleNamespace(phase="Running", reason=None, container_statuses=[]),
    )
    executor = KubernetesActionExecutor(core_api=fake_core_api)
    request = make_executor_request(
        "delete_failed_pod",
        {"pod_name": "api-0"},
        target=TargetRef(
            cluster="primary",
            namespace="payments",
            resource_kind="Pod",
            resource_name="api-0",
        ),
    )
    with pytest.raises(ExecutorRejected, match="failed"):
        await executor.execute(request)
    fake_core_api.delete_namespaced_pod.assert_not_called()


@pytest.mark.asyncio
async def test_delete_failed_pod_deletes_after_failed_phase(fake_core_api):
    fake_core_api.read_namespaced_pod.return_value = SimpleNamespace(
        metadata=_meta(name="api-0"),
        status=SimpleNamespace(phase="Failed", reason="Error", container_statuses=[]),
    )
    executor = KubernetesActionExecutor(core_api=fake_core_api)
    result = await executor.execute(
        make_executor_request(
            "delete_failed_pod",
            {"pod_name": "api-0"},
            target=TargetRef(
                cluster="primary",
                namespace="payments",
                resource_kind="Pod",
                resource_name="api-0",
            ),
        )
    )
    fake_core_api.delete_namespaced_pod.assert_awaited_once()
    assert result.changed is True


@pytest.mark.asyncio
async def test_inspect_workloads_returns_bounded_identity(fake_apps_api):
    fake_apps_api.list_namespaced_deployment = AsyncMock(
        return_value=SimpleNamespace(
            items=[
                SimpleNamespace(
                    metadata=_meta(name="api", resource_version="91", generation=3),
                    spec=SimpleNamespace(replicas=2),
                    status=SimpleNamespace(ready_replicas=2),
                )
            ]
        )
    )
    payload = await KubernetesActionExecutor(apps_api=fake_apps_api).inspect_workloads(
        cluster="primary", namespace="payments", limit=20
    )
    assert payload["items"][0]["name"] == "api"
    assert payload["items"][0]["replicas"] == 2
    assert "token" not in payload["items"][0]
