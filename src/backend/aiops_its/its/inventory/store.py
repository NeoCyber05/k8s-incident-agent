"""Per-process cache of the inventory topology, refreshed by revision.

``get()`` re-reads the revision at most every ``ttl_seconds`` and reparses the
document only when it changed. ``current()`` is the sync accessor for code that
cannot await (constructors); it returns the cached topology and schedules a
background refresh when stale. Until the first successful load, and whenever
MongoDB is unreachable with nothing cached, the repository YAML is used.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import time

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.its.inventory.service import InventoryService
from aiops_its.its.topology import Topology, default_topology_path, load_topology, parse_topology
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.inventory.store")


class TopologyStore:
    def __init__(
        self,
        *,
        database: Callable[[], AsyncDatabase] | None = None,
        ttl_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # A getter, not a database: the process-wide client may be closed and recreated.
        self.database = database
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self.revision: int | None = None
        self._topology: Topology | None = None
        self._fallback: Topology | None = None
        self._checked_at: float | None = None
        self._task: asyncio.Task | None = None

    def _fresh(self) -> bool:
        return self._checked_at is not None and self.clock() - self._checked_at < self.ttl_seconds

    def _yaml(self) -> Topology:
        if self._fallback is None:
            self._fallback = load_topology(default_topology_path())
        return self._fallback

    def _database(self) -> AsyncDatabase:
        if self.database is None:
            from aiops_its.platform_kernel.mongo import get_mongo_database

            self.database = get_mongo_database
        return self.database()

    async def refresh(self) -> None:
        try:
            service = InventoryService(self._database())
            revision = await service.revision()
            if revision != self.revision:
                if revision == 0:
                    self._topology = None
                else:
                    _, document = await service.document()
                    self._topology = parse_topology(document)
                self.revision = revision
        except Exception as exc:
            if self.revision is None:
                logger.error(f"ITS inventory unavailable, serving repository YAML: {exc}")
            else:
                logger.warning(f"ITS inventory refresh failed, keeping cached topology: {exc}")
        finally:
            self._checked_at = self.clock()

    async def get(self) -> Topology:
        if not self._fresh():
            await self.refresh()
        return self._topology or self._yaml()

    def current(self) -> Topology:
        if not self._fresh():
            self._schedule_refresh()
        return self._topology or self._yaml()

    def _schedule_refresh(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._task is None or self._task.done():
            self._task = loop.create_task(self.refresh())

    async def wait_for_refresh(self) -> None:
        """Test hook: await the background refresh scheduled by ``current()``."""
        if self._task is not None:
            await self._task


_store: TopologyStore | None = None


def get_topology_store() -> TopologyStore:
    global _store
    if _store is None:
        _store = TopologyStore()
    return _store
