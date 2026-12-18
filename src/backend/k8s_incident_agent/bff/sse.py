import asyncio
from datetime import datetime, timezone
import json
from typing import Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional, Set
from fastapi import Request

from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.bff.sse")


class SSEBroadcaster:
    def __init__(self):
        self._subscribers: Set[asyncio.Queue] = set()
        self._event_counter = 0

    def get_next_event_id(self) -> str:
        self._event_counter += 1
        return str(self._event_counter)

    def publish_nowait(self, event_name: str, payload: Dict[str, Any]) -> None:
        message = {"id": self.get_next_event_id(), "event": event_name, "data": json.dumps(payload)}
        for q in list(self._subscribers):
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                # A stalled client must not block live delivery to everyone else.
                pass

    async def broadcast(self, event_name: str, payload: Dict[str, Any]) -> None:
        self.publish_nowait(event_name, payload)

    async def subscribe(self, request: Request, allowed_topics: Optional[List[str]] = None) -> AsyncGenerator[str, None]:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)

        try:
            # Yield initial connection confirmation
            yield f"id: {self.get_next_event_id()}\nevent: connected\ndata: {json.dumps({'status': 'connected'})}\n\n"

            while True:
                if await request.is_disconnected():
                    break

                try:
                    # Wait for next event or send heartbeat every 15 seconds
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"id: {msg['id']}\nevent: {msg['event']}\ndata: {msg['data']}\n\n"
                except asyncio.TimeoutError:
                    # Heartbeat comment to keep connection alive
                    yield f": heartbeat {datetime.now(timezone.utc).isoformat()}\n\n"
        finally:
            self._subscribers.discard(q)


from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError


class MongoLiveEventRelay:
    """Watches MongoDB outbox_events change stream for live.* events and relays to SSE."""

    def __init__(self, broadcaster: SSEBroadcaster, *, db: AsyncDatabase):
        self._broadcaster = broadcaster
        self._db = db
        self._running = False
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._watch_loop())
        logger.info("mongo_live_event_relay_started")

    async def _watch_loop(self) -> None:
        pipeline = [
            {"$match": {"operationType": "insert", "fullDocument.topic": {"$regex": r"^live\."}}}
        ]
        coll = self._db.outbox_events
        while self._running:
            try:
                async with await coll.watch(pipeline) as stream:
                    async for change in stream:
                        if not self._running:
                            break
                        doc = change.get("fullDocument") or {}
                        topic = doc.get("topic", "")
                        event_name = topic.removeprefix("live.")
                        payload = doc.get("payload") or {}
                        self._broadcaster.publish_nowait(event_name, payload)
            except (asyncio.CancelledError, GeneratorExit):
                break
            except PyMongoError as exc:
                if not self._running:
                    break
                logger.warning(f"MongoLiveEventRelay stream error: {exc}, reconnecting...")
                await asyncio.sleep(1.0)
            except Exception as exc:
                if not self._running:
                    break
                logger.error(f"MongoLiveEventRelay unexpected error: {exc}")
                await asyncio.sleep(2.0)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


sse_broadcaster = SSEBroadcaster()
