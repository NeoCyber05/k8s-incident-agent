"""MongoDB message and event repository implementation for Chat Sessions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    ChatActor,
    ChatHistoryMessage,
    ChatMessage,
    ChatSession,
    ChatSessionEvent,
    MessageRole,
    SessionKind,
)
from k8s_incident_agent.chat_sessions.documents import (
    _ensure_utc,
    chat_message_from_document,
    chat_message_to_document,
    chat_session_event_from_document,
    chat_session_event_to_document,
)
from k8s_incident_agent.chat_sessions.repository import SessionNotFoundError


class MongoMessageRepository:
    """Manages chat messages and event sequence persistence on MongoDB."""

    def __init__(self, db: AsyncDatabase) -> None:
        self.db = db

    async def append_message(self, message: ChatMessage) -> None:
        doc = chat_message_to_document(message)
        await self.db.chat_messages.insert_one(doc)

        update_fields: dict[str, Any] = {
            "last_activity_at": _ensure_utc(message.created_at),
            "updated_at": _ensure_utc(message.created_at),
        }
        if message.actor_source in (ActorSource.WEB, ActorSource.TELEGRAM):
            update_fields["has_operator_activity"] = True

        await self.db.chat_sessions.update_one(
            {"_id": message.session_id},
            {"$set": update_fields},
        )

    async def add_user_message(
        self,
        session: ChatSession,
        run_id: str,
        actor: ChatActor,
        content: str,
        now: datetime,
    ) -> ChatMessage:
        msg_id = str(uuid4())
        msg = ChatMessage(
            id=msg_id,
            session_id=session.id,
            run_id=run_id,
            role=MessageRole.USER,
            actor_source=actor.source,
            actor_id=actor.actor_id,
            actor_display_name=actor.display_name,
            content=content,
            created_at=_ensure_utc(now),
        )
        await self.append_message(msg)

        update_set: dict[str, Any] = {
            "last_activity_at": _ensure_utc(now),
            "updated_at": _ensure_utc(now),
            "has_operator_activity": True,
        }
        if session.kind == SessionKind.ADHOC:
            update_set["archive_after"] = _ensure_utc(now + timedelta(hours=24))

        await self.db.chat_sessions.update_one(
            {"_id": session.id},
            {"$set": update_set},
        )

        await self.append_event(
            session_id=session.id,
            run_id=run_id,
            event_type="user_message",
            payload={"message_id": msg_id, "content": content},
            actor_source=actor.source,
            actor_id=actor.actor_id,
            now=now,
        )
        return msg

    async def append_event(
        self,
        session_id: str,
        run_id: str | None,
        event_type: str,
        payload: dict[str, Any],
        actor_source: ActorSource,
        actor_id: str,
        now: datetime,
    ) -> ChatSessionEvent:
        updated = await self.db.chat_sessions.find_one_and_update(
            {"_id": session_id},
            {
                "$inc": {"next_event_sequence": 1},
                "$set": {"updated_at": _ensure_utc(now)},
            },
            return_document=ReturnDocument.BEFORE,
        )
        if not updated:
            raise SessionNotFoundError(f"Session {session_id} not found")

        seq = int(updated.get("next_event_sequence", 1))
        event = ChatSessionEvent(
            id=str(uuid4()),
            session_id=session_id,
            sequence=seq,
            event_type=event_type,
            payload=payload or {},
            actor_source=actor_source,
            actor_id=actor_id,
            run_id=run_id,
            created_at=_ensure_utc(now),
        )
        await self.db.chat_session_events.insert_one(chat_session_event_to_document(event))
        return event

    async def list_events(
        self,
        session_id: str,
        after: int = 0,
        limit: int = 100,
        after_sequence: int | None = None,
    ) -> list[ChatSessionEvent]:
        seq_after = after_sequence if after_sequence is not None else after
        cursor = self.db.chat_session_events.find(
            {"session_id": session_id, "sequence": {"$gt": int(seq_after)}}
        ).sort("sequence", 1).limit(limit)

        results = []
        async for doc in cursor:
            results.append(chat_session_event_from_document(doc))
        return results

    async def load_history(
        self, session_id: str, limit: int = 20, before_message_id: str | None = None
    ) -> list[ChatHistoryMessage]:
        query: dict[str, Any] = {"session_id": session_id}
        if before_message_id is not None:
            target_msg = await self.db.chat_messages.find_one({"_id": before_message_id})
            if target_msg is not None:
                query["$or"] = [
                    {"created_at": {"$lt": target_msg["created_at"]}},
                    {"created_at": target_msg["created_at"], "_id": {"$lt": before_message_id}},
                ]

        cursor = self.db.chat_messages.find(query).sort([("created_at", -1), ("_id", -1)]).limit(limit)
        docs = []
        async for doc in cursor:
            docs.append(doc)

        return [
            ChatHistoryMessage(
                id=doc["_id"],
                role=doc["role"],
                content=doc["content"],
                created_at=_ensure_utc(doc["created_at"]),
            )
            for doc in reversed(docs)
        ]
