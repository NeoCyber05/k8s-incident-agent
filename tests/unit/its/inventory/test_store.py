from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.its.inventory.document import put_item
from aiops_its.its.inventory.models import ItsInventoryModel  # noqa: F401
from aiops_its.its.inventory.service import InventoryService
from aiops_its.its.inventory.store import TopologyStore
from aiops_its.its.topology import get_configured_topology, load_configured_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def add_device(session_factory, device_id: str, port: str) -> None:
    async with session_factory() as session:
        await InventoryService(session).apply(
            lambda doc: put_item(doc, "devices", device_id, {"type": "camera", "switch_id": "SW-01", "port": port}, create=True)
        )


@pytest.mark.asyncio
async def test_empty_db_serves_yaml_topology(session_factory):
    store = TopologyStore(session_factory=session_factory, clock=Clock())
    topology = await store.get()
    assert "CAM-01" in topology


@pytest.mark.asyncio
async def test_reloads_only_after_ttl_and_revision_change(session_factory):
    clock = Clock()
    store = TopologyStore(session_factory=session_factory, ttl_seconds=5, clock=clock)
    await store.get()
    await add_device(session_factory, "CAM-90", "8")

    assert "CAM-90" not in await store.get()  # still inside TTL
    clock.now += 6
    assert "CAM-90" in await store.get()
    assert store.revision == 1


@pytest.mark.asyncio
async def test_db_failure_keeps_last_good_topology(session_factory):
    clock = Clock()
    store = TopologyStore(session_factory=session_factory, ttl_seconds=5, clock=clock)
    await add_device(session_factory, "CAM-91", "8")
    assert "CAM-91" in await store.get()

    def broken():
        raise RuntimeError("db down")

    store.session_factory = broken
    clock.now += 6
    assert "CAM-91" in await store.get()


@pytest.mark.asyncio
async def test_current_is_sync_and_schedules_refresh(session_factory):
    clock = Clock()
    store = TopologyStore(session_factory=session_factory, ttl_seconds=5, clock=clock)
    await add_device(session_factory, "CAM-92", "8")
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
