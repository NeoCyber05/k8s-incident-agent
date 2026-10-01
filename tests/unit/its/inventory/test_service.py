from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.its.catalog import TopologyConfigurationError
from aiops_its.its.inventory.document import put_item
from aiops_its.its.inventory.models import ItsInventoryModel  # noqa: F401 - registers table
from aiops_its.its.inventory.service import InventoryService
from aiops_its.platform_kernel.database import Base


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.mark.asyncio
async def test_empty_inventory_serves_yaml_seed_at_revision_zero(session_factory):
    async with session_factory() as session:
        revision, document = await InventoryService(session).document()
    assert revision == 0
    assert "CAM-01" in document["devices"]
    assert "camera" in document["device_types"]


@pytest.mark.asyncio
async def test_apply_persists_and_bumps_revision(session_factory):
    add_cam = lambda doc: put_item(  # noqa: E731
        doc, "devices", "CAM-99", {"type": "camera", "switch_id": "SW-01", "port": "9"}, create=True
    )
    async with session_factory() as session:
        revision, _ = await InventoryService(session).apply(add_cam)
    assert revision == 1
    async with session_factory() as session:
        service = InventoryService(session)
        assert await service.revision() == 1
        _, document = await service.document()
    assert "CAM-99" in document["devices"]


@pytest.mark.asyncio
async def test_invalid_change_is_rejected_and_nothing_is_saved(session_factory):
    def break_it(doc):
        doc = dict(doc)
        doc["devices"] = {**doc["devices"], "ORPHAN": {"type": "camera"}}
        return doc

    async with session_factory() as session:
        with pytest.raises(TopologyConfigurationError):
            await InventoryService(session).apply(break_it)
    async with session_factory() as session:
        assert await InventoryService(session).revision() == 0
