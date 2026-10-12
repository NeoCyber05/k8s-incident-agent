"""Read and atomically edit the ITS inventory document (MongoDB).

The inventory is one document (``its_inventory/current``) with a revision.
Writes are optimistic: re-read, re-run the pure ``change`` and retry when another
writer bumped the revision first, after a short jittered backoff. The ``its_assets`` projection is rewritten in
the same transaction, so geo queries never see a different revision than the
inventory.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import bson.errors
import yaml
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from aiops_its.its.assets.repository import AssetRepository
from aiops_its.its.inventory.document import normalize
from aiops_its.its.inventory.schema import INVENTORY_COLLECTION, INVENTORY_DOC_ID
from aiops_its.its.topology import (
    Topology,
    TopologyConfigurationError,
    default_topology_path,
    parse_topology,
)

Change = Callable[[dict[str, Any]], dict[str, Any]]
MAX_APPLY_ATTEMPTS = 10
RETRY_BASE_SECONDS = 0.01
# Caps a single backoff sleep at RETRY_BASE_SECONDS * 2**5 = 0.32 s.
RETRY_MAX_EXPONENT = 5


class InventoryConcurrencyError(RuntimeError):
    """Other writers kept bumping the revision; the caller should retry later."""


class _RevisionMoved(Exception):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def seed_document(*, profile: str | None = None) -> dict[str, Any]:
    """The repository YAML, used until the first write persists the inventory."""
    path = default_topology_path()
    try:
        with path.open("r", encoding="utf-8") as stream:
            from aiops_its.its.fleet import expand_fleet
            return normalize(expand_fleet(yaml.safe_load(stream) or {}, profile))
    except (OSError, yaml.YAMLError) as exc:
        raise TopologyConfigurationError(f"Invalid ITS topology {path}: {exc}") from exc


class InventoryService:
    def __init__(self, db: AsyncDatabase) -> None:
        self.db = db
        self.collection = db[INVENTORY_COLLECTION]

    async def revision(self) -> int:
        row = await self.collection.find_one({"_id": INVENTORY_DOC_ID}, projection={"revision": 1})
        return int(row["revision"]) if row is not None else 0

    async def document(self) -> tuple[int, dict[str, Any]]:
        row = await self.collection.find_one({"_id": INVENTORY_DOC_ID})
        if row is None:
            return 0, seed_document()
        return int(row["revision"]), normalize(row["document"])

    async def apply(self, change: Change) -> tuple[int, dict[str, Any]]:
        """Run ``change`` on the current document, validate, save as the next revision."""
        for attempt in range(MAX_APPLY_ATTEMPTS):
            revision, current = await self.document()
            updated = normalize(change(current))
            topology = parse_topology(updated)
            try:
                bson.encode({"document": updated})
            except (OverflowError, bson.errors.InvalidDocument) as exc:
                raise TopologyConfigurationError(f"inventory value cannot be stored: {exc}") from exc
            try:
                await self._commit(revision, revision + 1, updated, topology)
            except _RevisionMoved:
                if attempt + 1 < MAX_APPLY_ATTEMPTS:
                    # Jitter spreads writers that lost the same race so they stop colliding.
                    await asyncio.sleep(random.uniform(0, RETRY_BASE_SECONDS * 2 ** min(attempt, RETRY_MAX_EXPONENT)))
                continue
            return revision + 1, updated
        raise InventoryConcurrencyError("inventory changed concurrently, retry")

    async def _commit(self, expected: int, new: int, document: dict[str, Any], topology: Topology) -> None:
        body = {"revision": new, "document": document, "updated_at": utc_now()}

        async def write(session: AsyncClientSession) -> None:
            if expected == 0:
                try:
                    await self.collection.insert_one({"_id": INVENTORY_DOC_ID, **body}, session=session)
                except DuplicateKeyError as exc:
                    raise _RevisionMoved from exc
            else:
                result = await self.collection.replace_one(
                    {"_id": INVENTORY_DOC_ID, "revision": expected}, body, session=session
                )
                if result.matched_count != 1:
                    raise _RevisionMoved
            await AssetRepository(self.db).replace_projection(topology, new, session=session)

        async with self.db.client.start_session() as session:
            # Retries TransientTransactionError (write conflicts) itself; _RevisionMoved aborts and propagates.
            await session.with_transaction(write)
