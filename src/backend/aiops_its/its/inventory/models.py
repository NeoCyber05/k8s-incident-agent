"""Legacy row model of the ITS inventory (dataclass format, SQL-free)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

INVENTORY_ROW_ID = 1


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class ItsInventoryModel:
    id: int = 1
    revision: int = 1
    document: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime = field(default_factory=utc_now)
