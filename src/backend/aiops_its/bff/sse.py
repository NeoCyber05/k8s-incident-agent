import asyncio
from datetime import datetime, timezone
import json
from typing import Any, AsyncGenerator, Awaitable, Callable, Dict, List, Optional, Set
from fastapi import Request

from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.bff.sse")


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


class LiveEventRelay:
    """LISTENs on the live-event channel and forwards each event to SSE subscribers."""

    def __init__(
        self,
        broadcaster: SSEBroadcaster,
        *,
        dsn: str | None = None,
        channel: str | None = None,
        connect: Callable[[str], Awaitable[Any]] | None = None,
    ) -> None:
        from aiops_its.platform_kernel.config import settings
        from aiops_its.platform_kernel.work_wake import database_url_to_asyncpg_dsn

        self._broadcaster = broadcaster
        self._dsn = dsn or database_url_to_asyncpg_dsn(settings.DATABASE_URL)
        self._channel = channel or settings.LIVE_EVENT_CHANNEL
        self._connect = connect
        self._connection: Any | None = None

    def _on_notify(self, _connection: Any, _pid: int, _channel: str, raw: str) -> None:
        from aiops_its.platform_kernel.live_events import decode_envelope

        decoded = decode_envelope(raw)
        if decoded is not None:
            self._broadcaster.publish_nowait(*decoded)

    async def start(self) -> None:
        connect = self._connect
        if connect is None:
            import asyncpg

            connect = asyncpg.connect
        self._connection = await connect(self._dsn)
        await self._connection.add_listener(self._channel, self._on_notify)
        logger.info("live_event_relay_started")

    async def stop(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None


sse_broadcaster = SSEBroadcaster()
