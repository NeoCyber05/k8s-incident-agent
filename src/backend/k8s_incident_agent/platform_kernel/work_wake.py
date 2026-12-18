"""Work kinds and wake hint abstractions for background workers."""

from __future__ import annotations

import asyncio
from datetime import datetime
from enum import Enum
from typing import Any, Generic, Protocol, TypeVar, runtime_checkable

from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger(__name__)


class WorkKind(str, Enum):
    RCA = "rca"
    NOTIFICATION = "notification"
    CHAT_SESSION = "chat_session"


def database_url_to_asyncpg_dsn(url: str) -> str:
    for prefix in ("postgresql+asyncpg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


async def publish_work_wakeup(
    session: Any = None,
    *kinds: WorkKind,
    channel: str | None = None,
) -> None:
    """No-op in MongoDB-only operational mode; change streams handle waking."""
    pass


WorkItemT = TypeVar("WorkItemT")


@runtime_checkable
class DurableWorkRepository(Protocol, Generic[WorkItemT]):
    async def claim_due(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
        limit: int,
    ) -> list[WorkItemT]: ...

    async def next_due_at(self) -> datetime | None: ...

    async def renew_lease(
        self,
        work_id: str,
        claim_token: str,
        now: datetime,
        lease_seconds: int,
    ) -> bool: ...

    async def recover_expired_leases(self, now: datetime) -> int: ...


class PostgresWakeListener:
    """Legacy stub for PostgreSQL wake listener."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def wait(self, timeout_seconds: float = 1.0) -> set[WorkKind]:
        return set()

    async def close(self) -> None:
        pass
