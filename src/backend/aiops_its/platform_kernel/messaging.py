import asyncio
from datetime import datetime, timezone
import json
import os
from typing import Any, List, Optional, Protocol
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.platform_kernel.database import InboxEventModel, OutboxEventModel
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.messaging")


class EventPublisher(Protocol):
    async def publish(self, topic: str, partition_key: str, payload: str) -> None:
        ...


class KafkaEventPublisher:
    def __init__(self, bootstrap_servers: Optional[str] = None):
        # Retain the historical adapter without making Kafka part of Settings.
        self.bootstrap_servers = bootstrap_servers or os.getenv(
            "KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"
        )
        self._producer = None

    async def start(self) -> None:
        try:
            from aiokafka import AIOKafkaProducer
            self._producer = AIOKafkaProducer(bootstrap_servers=self.bootstrap_servers)
            await self._producer.start()
            logger.info(f"Connected Kafka producer to {self.bootstrap_servers}")
        except Exception as e:
            logger.warning(f"Could not connect real Kafka producer ({e}), running in offline/stub mode")

    async def stop(self) -> None:
        if self._producer:
            await self._producer.stop()

    async def publish(self, topic: str, partition_key: str, payload: str) -> None:
        if self._producer:
            key_bytes = partition_key.encode("utf-8")
            val_bytes = payload.encode("utf-8")
            await self._producer.send_and_wait(topic, key=key_bytes, value=val_bytes)
        else:
            logger.info(f"[StubPublisher] Published to {topic} [{partition_key}]: {payload[:100]}...")


class InboxRepository:
    @staticmethod
    async def claim(session: AsyncSession, consumer: str, event_id: str) -> bool:
        """Attempt to claim an event for idempotent consumption. Returns True if claimed, False if already processed."""
        stmt = select(InboxEventModel).where(
            InboxEventModel.consumer == consumer,
            InboxEventModel.event_id == event_id,
        )
        result = await session.execute(stmt)
        if result.scalar_one_or_none() is not None:
            return False

        inbox_entry = InboxEventModel(
            consumer=consumer,
            event_id=event_id,
            processed_at=datetime.now(timezone.utc),
        )
        session.add(inbox_entry)
        return True


class OutboxRepository:
    @staticmethod
    async def fetch_unpublished(session: AsyncSession, limit: int = 50) -> List[OutboxEventModel]:
        """Fetch unpublished outbox events ordered by created_at."""
        stmt = (
            select(OutboxEventModel)
            .where(OutboxEventModel.published_at.is_(None))
            .order_by(OutboxEventModel.created_at.asc())
            .limit(limit)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def mark_published(session: AsyncSession, event_id: str) -> None:
        stmt = (
            update(OutboxEventModel)
            .where(OutboxEventModel.event_id == event_id)
            .values(published_at=datetime.now(timezone.utc))
        )
        await session.execute(stmt)

    @staticmethod
    async def record_failure(session: AsyncSession, event_id: str, error: str) -> None:
        stmt = (
            update(OutboxEventModel)
            .where(OutboxEventModel.event_id == event_id)
            .values(
                attempts=OutboxEventModel.attempts + 1,
                last_error=error,
            )
        )
        await session.execute(stmt)
