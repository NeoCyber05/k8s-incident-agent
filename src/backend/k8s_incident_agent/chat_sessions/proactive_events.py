"""Idempotent publication of autonomous assistant output to a durable session."""

from datetime import datetime, timezone
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from pymongo import ReturnDocument

from k8s_incident_agent.chat_sessions.documents import chat_message_to_document, chat_session_event_to_document
from k8s_incident_agent.chat_sessions.domain import ActorSource, ChatMessage, ChatSessionEvent, MessageRole
from k8s_incident_agent.platform_kernel.mongo_transactions import run_transaction


async def append_agent_event_once(
    db: Any, *, session_id: str, event_key: str, event_type: str,
    payload: dict[str, Any], run_id: str | None = None,
    content: str | None = None, now: datetime | None = None,
) -> bool:
    now = now or datetime.now(timezone.utc)
    event_id = str(uuid5(NAMESPACE_URL, f"incident-assistant:{session_id}:{event_key}"))

    async def publish(transaction):
        if await db.chat_session_events.find_one({"_id": event_id}, session=transaction):
            return False
        updates = {"updated_at": now}
        if content:
            updates["last_activity_at"] = now
        chat = await db.chat_sessions.find_one_and_update(
            {"_id": session_id, "status": "ACTIVE"},
            {"$inc": {"next_event_sequence": 1}, "$set": updates},
            return_document=ReturnDocument.BEFORE, session=transaction,
        )
        if chat is None:
            return False
        event = ChatSessionEvent(
            id=event_id, session_id=session_id, sequence=int(chat.get("next_event_sequence", 1)),
            event_type=event_type, payload=payload, created_at=now, run_id=run_id,
            actor_source=ActorSource.AGENT, actor_id="incident-assistant",
        )
        await db.chat_session_events.insert_one(chat_session_event_to_document(event), session=transaction)
        if content:
            message = ChatMessage(
                id=event_id, session_id=session_id, role=MessageRole.ASSISTANT,
                actor_source=ActorSource.AGENT, actor_id="incident-assistant",
                actor_display_name="Operations Assistant", content=content, created_at=now, run_id=run_id,
            )
            await db.chat_messages.insert_one(chat_message_to_document(message), session=transaction)
        return True

    return await run_transaction(db, publish)
