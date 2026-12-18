"""Persistence operations for Telegram webhook ingestion and workers on MongoDB."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.agent.chat.schemas import ChatHistoryMessage
from k8s_incident_agent.telegram_chat.persistence import (
    TelegramChatMessageModel,
    TelegramChatTargetModel,
    TelegramChatUpdateModel,
    TelegramToolMessageModel,
)
from k8s_incident_agent.telegram_chat.schemas import TelegramInboundMessage, TelegramUpdateState


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class TelegramChatRepository:
    def __init__(self, session: Any) -> None:
        self.session = session

    @property
    def updates_col(self) -> Any:
        if hasattr(self.session, "telegram_chat_updates"):
            return self.session.telegram_chat_updates
        return self.session["telegram_chat_updates"]

    @property
    def messages_col(self) -> Any:
        if hasattr(self.session, "telegram_chat_messages"):
            return self.session.telegram_chat_messages
        return self.session["telegram_chat_messages"]

    @property
    def targets_col(self) -> Any:
        if hasattr(self.session, "telegram_chat_targets"):
            return self.session.telegram_chat_targets
        return self.session["telegram_chat_targets"]

    @property
    def tool_messages_col(self) -> Any:
        if hasattr(self.session, "telegram_tool_messages"):
            return self.session.telegram_tool_messages
        return self.session["telegram_tool_messages"]

    async def enqueue(self, message: TelegramInboundMessage) -> bool:
        existing = await self.updates_col.find_one({"_id": int(message.update_id)})
        if existing is not None:
            return False
        now = datetime.now(timezone.utc)
        doc = {
            "_id": int(message.update_id),
            "message_id": int(message.message_id) if message.message_id is not None else None,
            "chat_id": int(message.chat_id),
            "user_id": int(message.user_id),
            "username": message.username,
            "text": message.text,
            "state": TelegramUpdateState.QUEUED.value,
            "attempts": 0,
            "available_at": _ensure_utc(now),
            "claimed_at": None,
            "completed_at": None,
            "run_id": None,
            "last_error_code": None,
            "reply_to_message_id": int(message.reply_to_message_id) if message.reply_to_message_id is not None else None,
            "callback_query_id": message.callback_query_id,
            "callback_data": message.callback_data,
            "session_id": None,
            "created_at": _ensure_utc(now),
        }
        try:
            await self.updates_col.insert_one(doc)
            return True
        except Exception:
            return False

    async def claim_next(self) -> TelegramChatUpdateModel | None:
        now = datetime.now(timezone.utc)
        processing_users = await self.updates_col.distinct(
            "user_id", {"state": TelegramUpdateState.PROCESSING.value}
        )
        filter_query: dict[str, Any] = {
            "state": {"$in": [TelegramUpdateState.QUEUED.value, TelegramUpdateState.RETRYING.value]},
            "available_at": {"$lte": _ensure_utc(now)},
        }
        if processing_users:
            filter_query["user_id"] = {"$nin": processing_users}

        doc = await self.updates_col.find_one_and_update(
            filter_query,
            {
                "$set": {
                    "state": TelegramUpdateState.PROCESSING.value,
                    "claimed_at": _ensure_utc(now),
                },
                "$inc": {"attempts": 1},
            },
            sort=[("_id", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None
        return TelegramChatUpdateModel(
            update_id=doc["_id"],
            message_id=doc.get("message_id"),
            chat_id=doc["chat_id"],
            user_id=doc["user_id"],
            username=doc.get("username"),
            text=doc.get("text"),
            state=doc.get("state"),
            attempts=doc.get("attempts", 0),
            available_at=doc.get("available_at"),
            claimed_at=doc.get("claimed_at"),
            completed_at=doc.get("completed_at"),
            run_id=doc.get("run_id"),
            last_error_code=doc.get("last_error_code"),
            reply_to_message_id=doc.get("reply_to_message_id"),
            callback_query_id=doc.get("callback_query_id"),
            callback_data=doc.get("callback_data"),
            session_id=doc.get("session_id"),
            created_at=doc.get("created_at"),
        )

    async def recover_stale_claims(self, lease_seconds: int = 300) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
        res = await self.updates_col.update_many(
            {
                "state": TelegramUpdateState.PROCESSING.value,
                "$or": [
                    {"claimed_at": None},
                    {"claimed_at": {"$lt": _ensure_utc(cutoff)}},
                ],
            },
            {
                "$set": {
                    "state": TelegramUpdateState.QUEUED.value,
                    "claimed_at": None,
                }
            },
        )
        return res.modified_count

    async def add_history_message(
        self,
        *,
        chat_id: int,
        user_id: int,
        role: str,
        content: str,
        source_update_id: int | None = None,
        run_id: str | None = None,
    ) -> TelegramChatMessageModel:
        if source_update_id is not None:
            existing = await self.messages_col.find_one({
                "source_update_id": int(source_update_id),
                "role": role,
            })
            if existing is not None:
                return TelegramChatMessageModel(
                    chat_id=existing["chat_id"],
                    user_id=existing["user_id"],
                    role=existing["role"],
                    content=existing["content"],
                    source_update_id=existing.get("source_update_id"),
                    run_id=existing.get("run_id"),
                )
        now = datetime.now(timezone.utc)
        doc = {
            "_id": str(uuid.uuid4()),
            "chat_id": int(chat_id),
            "user_id": int(user_id),
            "role": role,
            "content": content,
            "source_update_id": int(source_update_id) if source_update_id is not None else None,
            "run_id": run_id,
            "session_id": None,
            "created_at": _ensure_utc(now),
        }
        await self.messages_col.insert_one(doc)
        return TelegramChatMessageModel(
            chat_id=chat_id,
            user_id=user_id,
            role=role,
            content=content,
            source_update_id=source_update_id,
            run_id=run_id,
        )

    async def get_history(
        self,
        chat_id: int,
        user_id: int,
        *,
        limit: int = 20,
        exclude_update_id: int | None = None,
    ) -> list[ChatHistoryMessage]:
        query: dict[str, Any] = {"chat_id": int(chat_id), "user_id": int(user_id)}
        if exclude_update_id is not None:
            query["$or"] = [
                {"source_update_id": None},
                {"source_update_id": {"$ne": int(exclude_update_id)}},
            ]
        cursor = self.messages_col.find(query).sort([("created_at", -1), ("_id", -1)]).limit(limit)
        docs = [doc async for doc in cursor]
        return [ChatHistoryMessage(role=row["role"], content=row["content"]) for row in reversed(docs)]

    async def reset_history(self, chat_id: int, user_id: int) -> int:
        res = await self.messages_col.delete_many({
            "chat_id": int(chat_id),
            "user_id": int(user_id),
        })
        return res.deleted_count

    async def save_tool_message(self, update_id: int, tool_call_id: str, telegram_message_id: str) -> None:
        doc = {
            "_id": f"{int(update_id)}:{tool_call_id}",
            "update_id": int(update_id),
            "tool_call_id": str(tool_call_id),
            "telegram_message_id": str(telegram_message_id),
            "created_at": _ensure_utc(datetime.now(timezone.utc)),
        }
        await self.tool_messages_col.update_one(
            {"_id": doc["_id"]},
            {"$set": doc},
            upsert=True,
        )

    async def get_tool_message(self, update_id: int, tool_call_id: str) -> str | None:
        doc = await self.tool_messages_col.find_one({
            "update_id": int(update_id),
            "tool_call_id": str(tool_call_id),
        })
        return doc.get("telegram_message_id") if doc else None

    async def mark_completed(self, update_id: int, *, run_id: str | None = None) -> None:
        now = datetime.now(timezone.utc)
        await self.updates_col.update_one(
            {"_id": int(update_id)},
            {
                "$set": {
                    "state": TelegramUpdateState.COMPLETED.value,
                    "completed_at": _ensure_utc(now),
                    "claimed_at": None,
                    "run_id": run_id,
                    "last_error_code": None,
                }
            },
        )

    async def mark_retrying(
        self,
        update_id: int,
        *,
        error_code: str,
        delay_seconds: float,
    ) -> None:
        now = datetime.now(timezone.utc)
        await self.updates_col.update_one(
            {"_id": int(update_id)},
            {
                "$set": {
                    "state": TelegramUpdateState.RETRYING.value,
                    "available_at": _ensure_utc(now + timedelta(seconds=delay_seconds)),
                    "claimed_at": None,
                    "last_error_code": error_code,
                }
            },
        )

    async def mark_failed(self, update_id: int, *, error_code: str) -> None:
        now = datetime.now(timezone.utc)
        await self.updates_col.update_one(
            {"_id": int(update_id)},
            {
                "$set": {
                    "state": TelegramUpdateState.FAILED.value,
                    "completed_at": _ensure_utc(now),
                    "claimed_at": None,
                    "last_error_code": error_code,
                }
            },
        )

    async def get_target(self, chat_id: int, user_id: int) -> str | None:
        doc = await self.targets_col.find_one({"_id": f"{int(chat_id)}:{int(user_id)}"})
        return doc.get("target_id") if doc else None

    async def set_target(self, chat_id: int, user_id: int, target_id: str) -> None:
        now = datetime.now(timezone.utc)
        await self.targets_col.update_one(
            {"_id": f"{int(chat_id)}:{int(user_id)}"},
            {
                "$set": {
                    "chat_id": int(chat_id),
                    "user_id": int(user_id),
                    "target_id": str(target_id),
                    "updated_at": _ensure_utc(now),
                }
            },
            upsert=True,
        )

    async def get_adhoc_session(self, chat_id: int, user_id: int) -> str | None:
        doc = await self.targets_col.find_one({"_id": f"{int(chat_id)}:{int(user_id)}"})
        return doc.get("adhoc_session_id") if doc else None

    async def set_adhoc_session(self, chat_id: int, user_id: int, adhoc_session_id: str) -> None:
        now = datetime.now(timezone.utc)
        await self.targets_col.update_one(
            {"_id": f"{int(chat_id)}:{int(user_id)}"},
            {
                "$set": {
                    "chat_id": int(chat_id),
                    "user_id": int(user_id),
                    "adhoc_session_id": str(adhoc_session_id),
                    "updated_at": _ensure_utc(now),
                },
                "$setOnInsert": {"target_id": ""},
            },
            upsert=True,
        )

    async def get_max_update_id(self) -> int | None:
        doc = await self.updates_col.find_one({}, sort=[("_id", -1)])
        return doc["_id"] if doc else None
