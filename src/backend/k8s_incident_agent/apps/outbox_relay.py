import asyncio
from datetime import datetime, timezone
import json
from typing import Any, Optional

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.platform_kernel.messaging import EventPublisher, KafkaEventPublisher
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database, open_db
from k8s_incident_agent.platform_kernel.mongo_messaging import MongoOutboxRepository
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.platform_kernel.mongo import commit_unit

logger = get_logger("k8s_incident_agent.outbox_relay")


class OutboxRelayWorker:
    def __init__(
        self,
        session_factory: Any = None,
        publisher: Optional[EventPublisher] = None,
        db: Optional[AsyncDatabase] = None,
        worker_id: str = "outbox_relay_1",
    ):
        if db is None and isinstance(session_factory, AsyncDatabase):
            db = session_factory
        if db is None and session_factory is None:
            db = get_mongo_database()
        self.db = db
        self.session_factory = session_factory
        self.publisher = publisher or KafkaEventPublisher()
        self.worker_id = worker_id
        if self.db is not None:
            self.mongo_outbox = MongoOutboxRepository(self.db)
        else:
            self.mongo_outbox = None

    async def process_batch(self, batch_size: int = 50) -> int:
        if self.mongo_outbox is not None:
            now = datetime.now(timezone.utc)
            claims = await self.mongo_outbox.claim_batch(
                worker_id=self.worker_id,
                now=now,
                batch_size=batch_size,
            )
            if not claims:
                return 0

            published_count = 0
            for claim in claims:
                doc = claim.document
                topic = doc.get("topic", "")
                partition_key = doc.get("partition_key", "")
                raw_payload = doc.get("payload", "")
                payload_str = json.dumps(raw_payload) if isinstance(raw_payload, dict) else str(raw_payload)

                try:
                    await self.publisher.publish(
                        topic=topic,
                        partition_key=partition_key,
                        payload=payload_str,
                    )
                    ack_now = datetime.now(timezone.utc)
                    await self.mongo_outbox.mark_published(claim, now=ack_now)
                    published_count += 1
                except Exception as ex:
                    logger.error(f"Failed to publish event {claim.work_id}: {ex}")
                    fail_now = datetime.now(timezone.utc)
                    await self.mongo_outbox.record_failure(claim, now=fail_now, error_message=str(ex))

            return published_count

        if self.session_factory is not None:
            from k8s_incident_agent.platform_kernel.messaging import OutboxRepository
            async with open_db(self.session_factory) as session:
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

                await commit_unit(session)
                return published_count
        return 0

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


async def main(db: Optional[AsyncDatabase] = None):
    worker = OutboxRelayWorker(db=db)
    await worker.run_loop()


if __name__ == "__main__":
    asyncio.run(main())
