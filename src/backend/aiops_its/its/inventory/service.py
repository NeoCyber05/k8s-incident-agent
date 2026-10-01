"""Read and atomically edit the ITS inventory document."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.its.inventory.document import normalize
from aiops_its.its.inventory.models import INVENTORY_ROW_ID, ItsInventoryModel, utc_now
from aiops_its.its.topology import TopologyConfigurationError, default_topology_path, parse_topology

Change = Callable[[dict[str, Any]], dict[str, Any]]


def seed_document() -> dict[str, Any]:
    """The repository YAML, used until the first write persists the inventory."""
    path = default_topology_path()
    try:
        with path.open("r", encoding="utf-8") as stream:
            return normalize(yaml.safe_load(stream) or {})
    except (OSError, yaml.YAMLError) as exc:
        raise TopologyConfigurationError(f"Invalid ITS topology {path}: {exc}") from exc


class InventoryService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def revision(self) -> int:
        value = await self.session.scalar(
            select(ItsInventoryModel.revision).where(ItsInventoryModel.id == INVENTORY_ROW_ID)
        )
        return int(value or 0)

    async def document(self) -> tuple[int, dict[str, Any]]:
        row = await self.session.get(ItsInventoryModel, INVENTORY_ROW_ID)
        if row is None:
            return 0, seed_document()
        return int(row.revision), normalize(row.document)

    async def apply(self, change: Change) -> tuple[int, dict[str, Any]]:
        """Run ``change`` on the current document under a row lock, validate, save, bump revision."""
        row = await self.session.scalar(
            select(ItsInventoryModel).where(ItsInventoryModel.id == INVENTORY_ROW_ID).with_for_update()
        )
        current = normalize(row.document) if row is not None else seed_document()
        updated = normalize(change(current))
        parse_topology(updated)
        if row is None:
            row = ItsInventoryModel(id=INVENTORY_ROW_ID, revision=0, document=updated, updated_at=utc_now())
            self.session.add(row)
        row.revision = int(row.revision) + 1
        row.document = updated
        row.updated_at = utc_now()
        await self.session.commit()
        return int(row.revision), updated
