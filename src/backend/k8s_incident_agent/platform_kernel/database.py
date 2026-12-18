"""Legacy database compatibility stubs for MongoDB cutover.

Product runtime runs 100% on MongoDB. This module provides zero-SQL backward compatibility
stubs for any legacy references during the transition.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, List, Optional
import uuid

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.events import EventEnvelope


class _DummyMetadata:
    def create_all(self, *args: Any, **kwargs: Any) -> None:
        pass

    def drop_all(self, *args: Any, **kwargs: Any) -> None:
        pass


class Base:
    metadata: Any = _DummyMetadata()


@dataclass
class OutboxEventModel:
    event_id: str = ""
    topic: str = ""
    partition_key: str = ""
    payload: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    published_at: Optional[datetime] = None
    attempts: int = 0
    last_error: Optional[str] = None


@dataclass
class InboxEventModel:
    consumer: str = ""
    event_id: str = ""
    processed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class _DummyAsyncSession:
    def __init__(self) -> None:
        pass

    async def __aenter__(self) -> "_DummyAsyncSession":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        pass

    async def commit(self) -> None:
        pass

    async def rollback(self) -> None:
        pass

    async def close(self) -> None:
        pass

    def add(self, *a: Any, **kw: Any) -> None:
        pass

    def add_all(self, *a: Any, **kw: Any) -> None:
        pass

    async def execute(self, *a: Any, **kw: Any) -> Any:
        return None

    async def scalar(self, *a: Any, **kw: Any) -> Any:
        return None

    async def scalars(self, *a: Any, **kw: Any) -> Any:
        class _Scalars:
            def all(self) -> list:
                return []

            def first(self) -> Any:
                return None

        return _Scalars()


class _DummyEngine:
    def __init__(self, url: str = "") -> None:
        self.url = url

    async def dispose(self) -> None:
        pass


def get_engine(db_url: str | None = None) -> Any:
    return _DummyEngine(db_url or getattr(settings, "DATABASE_URL", "") or "")


def get_session_factory(engine: Any = None) -> Any:
    def _factory() -> _DummyAsyncSession:
        return _DummyAsyncSession()

    return _factory


async def get_db_session() -> AsyncGenerator[Any, None]:
    async with _DummyAsyncSession() as session:
        yield session


class UnitOfWork:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def commit_with_events(self, events: List[EventEnvelope[Any]]) -> None:
        pass
