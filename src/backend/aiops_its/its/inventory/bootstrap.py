"""Startup step: make ``its_assets`` match the topology the API serves.

Idempotent. The legacy PostgreSQL inventory (demo data) is not imported.
Run: ``python -m aiops_its.its.inventory.bootstrap``.

``AssetRepository.replace_projection`` is not atomic without a transaction
session (see its docstring). This module calls it without a session on
purpose: it runs once, synchronously, inside the API container's startup
command, before uvicorn starts serving requests, so there is no concurrent
writer at that point.
"""

from __future__ import annotations

import asyncio

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.its.assets.repository import AssetRepository
from aiops_its.its.inventory.service import InventoryService
from aiops_its.its.topology import default_topology_path, load_topology, parse_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.inventory.bootstrap")


async def bootstrap_inventory(db: AsyncDatabase, *, backend: str) -> str:
    assets = AssetRepository(db)
    if backend != "db":
        await assets.replace_projection(load_topology(default_topology_path()), 0)
        return "yaml-projected"
    revision, document = await InventoryService(db).document()
    await assets.replace_projection(parse_topology(document), revision)
    return "projected-mongo" if revision > 0 else "seed-projected"


def main() -> None:
    from aiops_its.platform_kernel.mongo import close_mongo_client, get_mongo_database

    async def run() -> None:
        try:
            outcome = await bootstrap_inventory(get_mongo_database(), backend=settings.ITS_INVENTORY_BACKEND)
            logger.info(f"its_inventory_bootstrap outcome={outcome}")
        finally:
            await close_mongo_client()

    asyncio.run(run())


if __name__ == "__main__":
    main()
