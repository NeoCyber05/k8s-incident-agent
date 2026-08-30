import asyncio
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.platform_kernel.database import get_session_factory
from aiops_its.platform_kernel.messaging import EventPublisher, KafkaEventPublisher, OutboxRepository
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.outbox_relay")


class OutboxRelayWorker:
    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        publisher: Optional[EventPublisher] = None,
    ):
        self.session_factory = session_factory or get_session_factory()
        self.publisher = publisher or KafkaEventPublisher()

    async def process_batch(self, batch_size: int = 50) -> int:
        async with self.session_factory() as session:
            unpublished = await OutboxRepository.fetch_unpublished(session, limit=batch_size)
            if not unpublished:
                return 0

            published_count = 0
            for item in unpublished:
                try:
                    await self.publisher.publish(
                        topic=item.topic,
                        partition_key=item.partition_key,
                        payload=item.payload,
                    )
                    await OutboxRepository.mark_published(session, item.event_id)
                    published_count += 1
                except Exception as ex:
                    logger.error(f"Failed to publish event {item.event_id}: {ex}")
                    await OutboxRepository.record_failure(session, item.event_id, str(ex))

            await session.commit()
            return published_count

    async def run_loop(self, poll_interval_seconds: float = 1.0) -> None:
        logger.info("Starting outbox relay worker loop...")
        if hasattr(self.publisher, "start"):
            await self.publisher.start()

        try:
            while True:
                count = await self.process_batch()
                if count == 0:
                    await asyncio.sleep(poll_interval_seconds)
        finally:
            if hasattr(self.publisher, "stop"):
                await self.publisher.stop()


async def main():
    worker = OutboxRelayWorker()
    await worker.run_loop()


if __name__ == "__main__":
    asyncio.run(main())
