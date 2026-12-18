"""MongoDB change-stream wake listener for low-latency queue hints."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.platform_kernel.work_wake import WorkKind

logger = get_logger("k8s_incident_agent.platform_kernel.mongo_wake")


@dataclass(frozen=True)
class QueueWatch:
    """Pairing of a MongoDB collection name and its associated WorkKind."""

    collection: str
    kind: WorkKind


class MongoWakeListener:
    """Listens on MongoDB collection change streams to wake background workers.

    Waking is an opportunistic hint; workers always query the queue collection
    directly as the authoritative source of truth.
    On first wait, always signals a sweep of all registered watches so backlog
    created while the worker was offline is picked up immediately.
    """

    def __init__(self, db: AsyncDatabase, watches: tuple[QueueWatch, ...]) -> None:
        self.db = db
        self.watches = watches
        self._initial_sweep_done = False
        self._notified_event = asyncio.Event()
        self._notified_kinds: set[WorkKind] = set()
        self._running = True
        self._tasks: list[asyncio.Task] = []

        # Start change stream watchers if database supports collections
        if hasattr(db, "get_collection") or hasattr(db, "__getitem__"):
            for watch in self.watches:
                task = asyncio.create_task(self._watch_collection(watch))
                self._tasks.append(task)

    async def _watch_collection(self, watch: QueueWatch) -> None:
        """Watch change stream inserts on the collection with exponential backoff reconnect."""
        coll = self.db[watch.collection]
        pipeline = [{"$match": {"operationType": "insert"}}]

        while self._running:
            try:
                async with await coll.watch(pipeline) as stream:
                    async for _change in stream:
                        if not self._running:
                            break
                        self._notified_kinds.add(watch.kind)
                        self._notified_event.set()
            except (asyncio.CancelledError, GeneratorExit):
                break
            except PyMongoError as exc:
                if not self._running:
                    break
                logger.warning(
                    f"Change stream error on {watch.collection} ({exc}), waking worker and reconnecting..."
                )
                # Wake worker on disconnect/reconnect so no work is missed during downtime
                self._notified_kinds.add(watch.kind)
                self._notified_event.set()
                await asyncio.sleep(1.0)
            except Exception as exc:
                if not self._running:
                    break
                logger.error(f"Unexpected error watching {watch.collection}: {exc}")
                await asyncio.sleep(2.0)

    async def wait(self, timeout_seconds: float = 1.0) -> set[WorkKind]:
        """Wait for new work notifications.

        Returns all watched kinds on first invocation to sweep backlogs.
        Subsequent calls wait up to timeout_seconds for change stream inserts.
        """
        if not self._initial_sweep_done:
            self._initial_sweep_done = True
            return set(w.kind for w in self.watches)

        try:
            await asyncio.wait_for(self._notified_event.wait(), timeout=timeout_seconds)
            kinds = set(self._notified_kinds)
            self._notified_kinds.clear()
            self._notified_event.clear()
            return kinds
        except asyncio.TimeoutError:
            return set()

    async def close(self) -> None:
        """Stop listening and cleanly cancel watcher tasks."""
        self._running = False
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
