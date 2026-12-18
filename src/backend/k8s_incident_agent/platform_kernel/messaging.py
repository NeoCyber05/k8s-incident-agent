"""Event publishing and messaging contracts."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
from typing import Any, List, Optional, Protocol

from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.messaging")


class EventPublisher(Protocol):
    async def publish(self, topic: str, partition_key: str, payload: str) -> None:
        ...


class KafkaEventPublisher:
    def __init__(self, bootstrap_servers: Optional[str] = None):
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


from k8s_incident_agent.platform_kernel.mongo_messaging import (
    MongoInboxRepository,
    MongoOutboxRepository,
)

InboxRepository = MongoInboxRepository
OutboxRepository = MongoOutboxRepository
