from __future__ import annotations

import json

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
        self.sources = []
        self.fail = fail

    async def device_action(self, device_id, action, *, site_source="simulator"):
        self.calls.append((device_id, action))
        self.sources.append(site_source)
        if self.fail:
            raise httpx.ConnectError("down")
        return {"device_id": device_id, "action": action, "recovered": True, "up": True}

    async def create_work_order(self, node_id, *, site_source="simulator", **fields):
        self.calls.append((node_id, "create_work_order", fields))
        self.sources.append(site_source)
        if self.fail:
            raise httpx.ConnectError("down")
        return {"work_order_id": "WO-00001", "status": "open", "node_id": node_id, **fields}


WORK_ORDER = {"category": "power", "priority": "P1", "summary": "Mains lost at CB-01, UPS exhausted"}


def work_order_request(node="CB-01", kind="Cabinet", site="nga-tu-so", **arguments):
    return ExecutorRequest(
        action_name="its_create_field_work_order",
        target=target(device=node, site=site, kind=kind),
        arguments={"node_id": node, **WORK_ORDER, **arguments},
    )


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


async def test_work_order_is_created_for_infrastructure_nodes(topology):
    client = FakeFieldClient()
    result = await ItsFieldActionExecutor(client, topology).execute(work_order_request())
    assert client.calls == [("CB-01", "create_work_order", WORK_ORDER)]
    assert result.identity == {"kind": "Cabinet", "name": "CB-01", "namespace": "nga-tu-so"}
    assert result.changed_fields["work_order_id"] == "WO-00001"


@pytest.mark.parametrize(
    "req, message",
    [
        (work_order_request(node="nga-tu-so", kind="Cabinet"), "not in the ITS topology"),
        (work_order_request(kind="Switch"), "resource_kind does not match"),
        (work_order_request(site="nga-tu-vong"), "namespace does not match"),
    ],
)
async def test_work_order_rejects_mismatched_targets(topology, req, message):
    client = FakeFieldClient()
    with pytest.raises(ExecutorRejected, match=message):
        await ItsFieldActionExecutor(client, topology).execute(req)
    assert client.calls == []


async def test_device_actions_reject_infrastructure_nodes(topology):
    req = ExecutorRequest(
        action_name="its_reset_poe_port",
        target=target(device="SW-01", kind="Switch"),
        arguments={"device_id": "SW-01"},
    )
    with pytest.raises(ExecutorRejected, match="not in the ITS topology"):
        await ItsFieldActionExecutor(FakeFieldClient(), topology).execute(req)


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
    # Infrastructure kinds are allowlisted for work orders only.
    assert not policy.evaluate(definition, target(device="SW-01", kind="Switch"), scopes).allowed
    work_order = registry.get("its_create_field_work_order")
    assert policy.evaluate(work_order, target(device="SW-01", kind="Switch"), scopes).allowed
    assert not policy.evaluate(work_order, target(kind="Deployment"), scopes).allowed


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


async def test_field_client_posts_work_orders():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        return httpx.Response(201, json={"work_order_id": "WO-00001"})

    client = ItsFieldClient("http://sim:9106", transport=httpx.MockTransport(handler))
    assert await client.create_work_order("CB-01", **WORK_ORDER) == {"work_order_id": "WO-00001"}
    assert seen == {"url": "http://sim:9106/work-orders", "body": {"node_id": "CB-01", **WORK_ORDER}}


async def test_real_site_actions_are_routed_to_the_field_gateway():
    from tests.unit.its.hybrid_doc import hybrid_topology

    topology = hybrid_topology()
    client = FakeFieldClient()
    executor = ItsFieldActionExecutor(client, topology)
    await executor.execute(request(device="CAM-LAB-02", site="lab-vdt"))
    await executor.execute(work_order_request(node="CB-LAB-01", site="lab-vdt"))
    await executor.execute(request())  # simulated site
    assert client.calls[0] == ("CAM-LAB-02", "reset_poe_port")
    assert client.sources == ["real", "real", "simulator"]


async def test_field_client_picks_backend_by_site_source():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((str(req.url), req.headers.get("X-Simulator-Token")))
        return httpx.Response(200, json={})

    client = ItsFieldClient(
        "http://sim:9106",
        token="sim-token",
        gateway_url="http://gw:9108",
        gateway_token="gw-token",
        transport=httpx.MockTransport(handler),
    )
    await client.device_action("CAM-LAB-02", "reset_poe_port", site_source="real")
    await client.create_work_order("CB-LAB-01", **WORK_ORDER, site_source="real")
    await client.device_action("CAM-02", "reboot_device")
    assert seen == [
        ("http://gw:9108/devices/CAM-LAB-02/actions/reset_poe_port", "gw-token"),
        ("http://gw:9108/work-orders", "gw-token"),
        ("http://sim:9106/devices/CAM-02/actions/reboot_device", "sim-token"),
    ]


def test_lab_site_is_allowlisted_for_field_actions():
    definition = build_default_action_registry().get("its_reset_poe_port")
    lab = target(device="CAM-LAB-02", site="lab-vdt")
    assert ActionPolicy().evaluate(definition, lab, ["actions:approve"]).allowed
