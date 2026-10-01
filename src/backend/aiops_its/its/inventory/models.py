"""Single-row store for the ITS inventory document."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.platform_kernel.database import Base

INVENTORY_ROW_ID = 1


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ItsInventoryModel(Base):
    __tablename__ = "its_inventory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    document: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
