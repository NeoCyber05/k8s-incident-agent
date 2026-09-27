from __future__ import annotations

import httpx
import pytest

from aiops_its.actions.domain import TargetRef
from aiops_its.actions.executors.base import ExecutorError, ExecutorRejected, ExecutorRequest
from aiops_its.actions.executors.its import ItsFieldActionExecutor
from aiops_its.actions.policy import ActionPolicy
from aiops_its.actions.registry import build_default_action_registry
from aiops_its.its.field_client import ItsFieldClient
from aiops_its.its.topology import default_topology_path, load_topology


def target(device="CAM-02", site="nga-tu-so", kind="Camera", cluster="its-field"):
    return TargetRef(cluster=cluster, namespace=site, resource_kind=kind, resource_name=device)


def request(action="its_reset_poe_port", device="CAM-02", **target_values):
    return ExecutorRequest(
        action_name=action,
        target=target(device=target_values.pop("resource_name", device), **target_values),
        arguments={"device_id": device},
    )


class FakeFieldClient:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def device_action(self, device_id, action):
        self.calls.append((device_id, action))
        if self.fail:
            raise httpx.ConnectError("down")
        return {"device_id": device_id, "action": action, "recovered": True, "up": True}


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


async def test_reset_poe_calls_field_client(topology):
    client = FakeFieldClient()
    result = await ItsFieldActionExecutor(client, topology).execute(request())
    assert client.calls == [("CAM-02", "reset_poe_port")]
    assert result.changed is True
    assert result.identity == {"kind": "Camera", "name": "CAM-02", "namespace": "nga-tu-so"}
    assert result.output["recovered"] is True


@pytest.mark.parametrize(
    "req, message",
    [
        (request(resource_name="CAM-01"), "must equal"),
        (request(device="CAM-99"), "not in the ITS topology"),
        (request(site="nga-tu-vong"), "namespace does not match"),
        (request(kind="Sensor"), "resource_kind does not match"),
        (request(action="restart_workload"), "unsupported its action"),
    ],
)
async def test_executor_rejects_mismatched_targets_without_calling_devices(topology, req, message):
    client = FakeFieldClient()
    with pytest.raises(ExecutorRejected, match=message):
        await ItsFieldActionExecutor(client, topology).execute(req)
    assert client.calls == []


async def test_executor_wraps_device_errors(topology):
    with pytest.raises(ExecutorError):
        await ItsFieldActionExecutor(FakeFieldClient(fail=True), topology).execute(request())


def test_registry_and_allowlist_accept_its_targets_only():
    registry = build_default_action_registry()
    definition = registry.get("its_reset_poe_port")
    assert definition.executor_kind == "its"
    assert definition.risk.value == "low"
    policy = ActionPolicy()
    scopes = ["actions:approve"]
    assert policy.evaluate(definition, target(), scopes).allowed
    assert not policy.evaluate(definition, target(site="unknown-site"), scopes).allowed
    assert not policy.evaluate(definition, target(kind="Deployment"), scopes).allowed
    assert not policy.evaluate(definition, target(cluster="primary"), scopes).allowed
    with pytest.raises(Exception):
        definition.arguments_schema.model_validate({"device_id": "../etc"})


async def test_field_client_posts_to_simulator_with_token():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["token"] = req.headers.get("X-Simulator-Token")
        return httpx.Response(200, json={"recovered": True})

    client = ItsFieldClient("http://sim:9106", token="t", transport=httpx.MockTransport(handler))
    assert await client.device_action("CAM-02", "reset_poe_port") == {"recovered": True}
    assert seen == {"url": "http://sim:9106/devices/CAM-02/actions/reset_poe_port", "token": "t"}
    with pytest.raises(ValueError):
        await client.device_action("CAM-02", "factory_reset")
