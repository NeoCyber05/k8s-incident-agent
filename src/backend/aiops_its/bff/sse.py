import asyncio
from datetime import datetime, timezone
import json
from typing import Any, AsyncGenerator, Dict, List, Optional, Set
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

    async def broadcast(self, event_name: str, payload: Dict[str, Any]) -> None:
        event_id = self.get_next_event_id()
        message = {
            "id": event_id,
            "event": event_name,
            "data": json.dumps(payload),
        }
        for q in list(self._subscribers):
            try:
                q.put_nowait(message)
            except Exception:
                pass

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


sse_broadcaster = SSEBroadcaster()
