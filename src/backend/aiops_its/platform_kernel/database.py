import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, List, Optional
import uuid

from sqlalchemy import DateTime, Integer, String, Text, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.events import EventEnvelope


class Base(DeclarativeBase):
    pass


class OutboxEventModel(Base):
    __tablename__ = "outbox_event"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    topic: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    partition_key: Mapped[str] = mapped_column(String(256), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class InboxEventModel(Base):
    __tablename__ = "inbox_event"

    consumer: Mapped[str] = mapped_column(String(128), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


_engine: Optional[AsyncEngine] = None
_session_factory: Optional[async_sessionmaker[AsyncSession]] = None


def get_engine(db_url: str | None = None) -> AsyncEngine:
    global _engine
    if _engine is None or db_url is not None:
        url = db_url or settings.DATABASE_URL
        _engine = create_async_engine(url, echo=False, pool_pre_ping=True)
    return _engine


def get_session_factory(engine: AsyncEngine | None = None) -> async_sessionmaker[AsyncSession]:
    global _session_factory
    eng = engine or get_engine()
    if _session_factory is None or engine is not None:
        _session_factory = async_sessionmaker(eng, expire_on_commit=False)
    return _session_factory


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


class UnitOfWork:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit_with_events(self, events: List[EventEnvelope[Any]]) -> None:
        """Atomically persist pending changes and outbox events in one transaction."""
        for event in events:
            outbox_row = OutboxEventModel(
                event_id=event.event_id,
                topic=event.event_type,
                partition_key=event.partition_key,
                payload=event.model_dump_json(),
                created_at=event.timestamp,
                published_at=None,
                attempts=0,
            )
            self.session.add(outbox_row)

        await self.session.commit()
