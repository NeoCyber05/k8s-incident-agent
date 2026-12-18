"""Persistence repository for LLM settings, connections, and bindings on MongoDB."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.llm.contracts import LlmBindingPurpose
from k8s_incident_agent.llm.documents import (
    llm_binding_from_document,
    llm_binding_to_document,
    llm_connection_from_document,
    llm_connection_to_document,
    llm_settings_from_document,
    llm_settings_to_document,
)
from k8s_incident_agent.llm.models import (
    LLM_SETTINGS_ROW_ID,
    LlmBindingModel,
    LlmConnectionModel,
    LlmSettingsModel,
    utc_now,
)
from k8s_incident_agent.platform_kernel.errors import DomainError, NotFoundError

PURPOSES: tuple[LlmBindingPurpose, ...] = ("default", "assistant", "rca", "agent")


@dataclass
class LlmSettingsDTO:
    id: int
    revision: int
    provider: str
    base_url: str | None
    model: str
    timeout_seconds: float
    encrypted_api_key: dict[str, Any] | None
    api_key_hint: str | None
    updated_at: datetime | None


@dataclass
class LlmConnectionDTO:
    id: str
    name: str
    provider: str
    base_url: str | None
    model: str
    timeout_seconds: float
    encrypted_api_key: dict[str, Any] | None
    api_key_hint: str | None
    enabled: bool
    revision: int
    last_test: dict[str, Any] | None
    model_catalog: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


@dataclass
class LlmBindingDTO:
    purpose: str
    connection_id: str | None
    model: str | None
    revision: int
    updated_at: datetime


class LlmRepository:
    """Repository supporting MongoDB AsyncDatabase for LLM configurations."""

    def __init__(self, db: Any) -> None:
        self.db = db

    @property
    def is_mongo(self) -> bool:
        return True

    # -------------------------------------------------------------------------
    # LLM Settings (Legacy Singleton)
    # -------------------------------------------------------------------------

    async def get_settings(self, *, for_update: bool = False) -> LlmSettingsDTO | None:
        doc = await self.db["llm_settings"].find_one({"_id": LLM_SETTINGS_ROW_ID})
        if not doc:
            return None
        data = llm_settings_from_document(doc)
        return LlmSettingsDTO(**data)

    async def save_settings(
        self,
        *,
        provider: str,
        base_url: str | None,
        model: str,
        timeout_seconds: float,
        encrypted_api_key: dict[str, Any] | None,
        api_key_hint: str | None,
    ) -> LlmSettingsDTO:
        now = datetime.now(timezone.utc)
        existing = await self.db["llm_settings"].find_one({"_id": LLM_SETTINGS_ROW_ID})
        rev = (existing.get("revision", 0) + 1) if existing else 1
        doc = llm_settings_to_document(
            id=LLM_SETTINGS_ROW_ID,
            revision=rev,
            provider=provider,
            base_url=base_url,
            model=model,
            timeout_seconds=timeout_seconds,
            encrypted_api_key=encrypted_api_key,
            api_key_hint=api_key_hint,
            updated_at=now,
        )
        await self.db["llm_settings"].replace_one({"_id": LLM_SETTINGS_ROW_ID}, doc, upsert=True)
        return LlmSettingsDTO(**llm_settings_from_document(doc))

    async def reset_settings(self) -> None:
        await self.db["llm_settings"].delete_one({"_id": LLM_SETTINGS_ROW_ID})

    # -------------------------------------------------------------------------
    # LLM Connections
    # -------------------------------------------------------------------------

    async def list_connections(self) -> list[LlmConnectionDTO]:
        cursor = self.db["llm_connections"].find({}).sort("created_at", 1)
        results = []
        async for doc in cursor:
            data = llm_connection_from_document(doc)
            results.append(LlmConnectionDTO(**data))
        return results

    async def get_connection(
        self, connection_id: str, *, for_update: bool = False
    ) -> LlmConnectionDTO | None:
        doc = await self.db["llm_connections"].find_one({"_id": str(connection_id)})
        if not doc:
            return None
        return LlmConnectionDTO(**llm_connection_from_document(doc))

    async def create_connection(
        self,
        *,
        id: str | None = None,
        name: str,
        provider: str,
        base_url: str | None,
        model: str,
        timeout_seconds: float,
        encrypted_api_key: dict[str, Any] | None,
        api_key_hint: str | None,
        enabled: bool = True,
    ) -> LlmConnectionDTO:
        cid = str(id or uuid4())
        now = datetime.now(timezone.utc)
        doc = llm_connection_to_document(
            id=cid,
            name=name,
            provider=provider,
            base_url=base_url,
            model=model,
            timeout_seconds=timeout_seconds,
            encrypted_api_key=encrypted_api_key,
            api_key_hint=api_key_hint,
            enabled=enabled,
            revision=1,
            created_at=now,
            updated_at=now,
        )
        await self.db["llm_connections"].insert_one(doc)
        return LlmConnectionDTO(**llm_connection_from_document(doc))

    async def update_connection(
        self,
        connection_id: str,
        *,
        expected_revision: int,
        updates: dict[str, Any],
    ) -> LlmConnectionDTO:
        now = datetime.now(timezone.utc)
        query = {"_id": str(connection_id), "revision": expected_revision}
        set_fields = dict(updates)
        set_fields["updated_at"] = now
        inc_fields = {"revision": 1}
        doc = await self.db["llm_connections"].find_one_and_update(
            query,
            {"$set": set_fields, "$inc": inc_fields},
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            existing = await self.db["llm_connections"].find_one({"_id": str(connection_id)})
            if not existing:
                raise NotFoundError("Không tìm thấy kết nối AI")
            raise DomainError("Cấu hình đã được cập nhật ở nơi khác. Hãy tải lại trước khi lưu.", 409)
        return LlmConnectionDTO(**llm_connection_from_document(doc))

    async def record_connection_test(
        self,
        connection_id: str,
        expected_revision: int,
        last_test: dict[str, Any],
    ) -> bool:
        res = await self.db["llm_connections"].update_one(
            {"_id": str(connection_id), "revision": expected_revision},
            {"$set": {"last_test": last_test}},
        )
        return res.modified_count == 1

    async def record_connection_catalog(
        self,
        connection_id: str,
        expected_revision: int,
        model_catalog: dict[str, Any],
    ) -> bool:
        res = await self.db["llm_connections"].update_one(
            {"_id": str(connection_id), "revision": expected_revision},
            {"$set": {"model_catalog": model_catalog}},
        )
        return res.modified_count == 1

    async def count_connection_references(self, connection_id: str) -> int:
        cid = str(connection_id)
        binding_count = await self.db["llm_bindings"].count_documents({"connection_id": cid})
        session_count = await self.db["chat_sessions"].count_documents({"llm_selection.connection_id": cid})
        return binding_count + session_count

    # -------------------------------------------------------------------------
    # LLM Bindings
    # -------------------------------------------------------------------------

    async def ensure_bindings(self) -> list[LlmBindingDTO]:
        now = datetime.now(timezone.utc)
        existing_docs = {doc["_id"]: doc async for doc in self.db["llm_bindings"].find({})}
        missing_docs = []
        for p in PURPOSES:
            if p not in existing_docs:
                missing_docs.append(llm_binding_to_document(purpose=p, connection_id=None, model=None, revision=0, updated_at=now))
        if missing_docs:
            await self.db["llm_bindings"].insert_many(missing_docs)
            for d in missing_docs:
                existing_docs[d["_id"]] = d
        return [LlmBindingDTO(**llm_binding_from_document(existing_docs[p])) for p in PURPOSES]

    async def get_binding(self, purpose: str) -> LlmBindingDTO | None:
        doc = await self.db["llm_bindings"].find_one({"_id": str(purpose)})
        if not doc:
            return None
        return LlmBindingDTO(**llm_binding_from_document(doc))

    async def list_bindings(self) -> list[LlmBindingDTO]:
        return await self.ensure_bindings()

    async def update_binding(
        self,
        purpose: str,
        *,
        connection_id: str | None,
        model: str | None,
        expected_revision: int,
    ) -> LlmBindingDTO:
        now = datetime.now(timezone.utc)
        query = {"_id": str(purpose), "revision": expected_revision}
        set_fields = {
            "connection_id": str(connection_id) if connection_id else None,
            "model": str(model) if model else None,
            "updated_at": now,
        }
        inc_fields = {"revision": 1}
        doc = await self.db["llm_bindings"].find_one_and_update(
            query,
            {"$set": set_fields, "$inc": inc_fields},
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            raise DomainError("Binding đã được thay đổi ở nơi khác. Hãy tải lại trước khi lưu.", 409)
        return LlmBindingDTO(**llm_binding_from_document(doc))
