from __future__ import annotations

import pytest

from aiops_its import mongo_collections
from aiops_its.its.inventory.document import put_item
from aiops_its.its.inventory.service import InventoryService
from aiops_its.its.inventory.store import TopologyStore
from aiops_its.its.topology import get_configured_topology, load_configured_topology
from aiops_its.platform_kernel.config import settings


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
async def database(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    return lambda: mongo_db


async def add_device(database, device_id: str, port: str) -> None:
    await InventoryService(database()).apply(
        lambda doc: put_item(doc, "devices", device_id, {"type": "camera", "switch_id": "SW-01", "port": port}, create=True)
    )


async def test_empty_db_serves_yaml_topology(database):
    store = TopologyStore(database=database, clock=Clock())
    topology = await store.get()
    assert "CAM-01" in topology


async def test_reloads_only_after_ttl_and_revision_change(database):
    clock = Clock()
    store = TopologyStore(database=database, ttl_seconds=5, clock=clock)
    await store.get()
    await add_device(database, "CAM-90", "8")

    assert "CAM-90" not in await store.get()  # still inside TTL
    clock.now += 6
    assert "CAM-90" in await store.get()
    assert store.revision == 1


async def test_db_failure_keeps_last_good_topology(database):
    clock = Clock()
    store = TopologyStore(database=database, ttl_seconds=5, clock=clock)
    await add_device(database, "CAM-91", "8")
    assert "CAM-91" in await store.get()

    def broken():
        raise RuntimeError("db down")

    store.database = broken
    clock.now += 6
    assert "CAM-91" in await store.get()


async def test_current_is_sync_and_schedules_refresh(database):
    clock = Clock()
    store = TopologyStore(database=database, ttl_seconds=5, clock=clock)
    await add_device(database, "CAM-92", "8")
    first = store.current()  # nothing loaded yet: YAML fallback, refresh scheduled
    assert "CAM-01" in first and "CAM-92" not in first
    await store.wait_for_refresh()
    assert "CAM-92" in store.current()


@pytest.mark.asyncio
async def test_configured_loaders_use_yaml_backend_by_default(monkeypatch):
    monkeypatch.setattr(settings, "ITS_INVENTORY_BACKEND", "yaml")
    assert "CAM-01" in load_configured_topology()
    assert "CAM-01" in await get_configured_topology()


def test_tools_and_views_follow_the_configured_topology(monkeypatch):
    from aiops_its.agent.tools.its.base import ItsTopologyTool
    from aiops_its.its import topology as topology_module
    from aiops_its.its.topology import parse_topology
    from aiops_its.telegram_chat.its_field import ItsFieldViews

    first = topology_module.load_topology(topology_module.default_topology_path())
    second = parse_topology({"sites": {"x": {}}, "devices": {}})
    current = {"value": first}
    monkeypatch.setattr(topology_module, "load_configured_topology", lambda: current["value"])
    monkeypatch.setattr("aiops_its.agent.tools.its.base.load_configured_topology", lambda: current["value"])
    monkeypatch.setattr("aiops_its.telegram_chat.its_field.load_configured_topology", lambda: current["value"])

    class Probe(ItsTopologyTool):
        name = "probe"
        description = "probe"

        async def execute(self, **kwargs):  # pragma: no cover
            raise NotImplementedError

    tool = Probe()
    views = ItsFieldViews(None)
    assert tool.topology is first and views.topology is first
    current["value"] = second
    assert tool.topology is second and views.topology is second


class RecordingLogger:
    """Stand-in for store.logger: get_logger() disables propagate, so caplog
    cannot observe records emitted through it (verified separately); record
    calls directly instead."""

    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warning(self, message: str) -> None:
        self.warnings.append(message)


def broken():
    raise RuntimeError("db down")


async def test_refresh_failure_before_any_load_logs_error(monkeypatch):
    from aiops_its.its.inventory import store as store_module

    recorder = RecordingLogger()
    monkeypatch.setattr(store_module, "logger", recorder)

    store = TopologyStore(database=broken, clock=Clock())
    assert store.revision is None

    await store.refresh()

    assert len(recorder.errors) == 1
    assert "serving repository YAML" in recorder.errors[0]
    assert not recorder.warnings


async def test_refresh_failure_after_successful_load_logs_warning(database, monkeypatch):
    from aiops_its.its.inventory import store as store_module

    clock = Clock()
    store = TopologyStore(database=database, ttl_seconds=5, clock=clock)
    await add_device(database, "CAM-93", "8")
    assert "CAM-93" in await store.get()
    assert store.revision is not None

    recorder = RecordingLogger()
    monkeypatch.setattr(store_module, "logger", recorder)

    store.database = broken
    clock.now += 6
    assert "CAM-93" in await store.get()

    assert not recorder.errors
    assert len(recorder.warnings) == 1
    assert "serving repository YAML" not in recorder.warnings[0]
