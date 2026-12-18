"""MongoDB persistence for operator-defined log profiles (collection ``log_profiles``).

``_id`` is the log_type. ``revision`` gives optimistic concurrency.
severity_mapping is stored as ``[source, level]`` pairs because source values
such as ``1.0`` or ``$x`` are not safe document keys.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec
from k8s_incident_agent.rca.log_profiles import PARSERS, LogProfile, profile_from_mapping

LOG_PROFILES_COLLECTION = "log_profiles"
_PROFILE_FIELDS = ("log_type", "parser", "parser_expression", "field_mapping", "query_templates", "multiline")
_OPTIONAL_FIELDS = ("parser_expression", "multiline")


class LogProfileNotFoundError(LookupError):
    """No stored profile has this log_type."""


class LogProfileConflictError(RuntimeError):
    """Duplicate log_type or a stale revision."""


def log_profiles_collection_spec() -> CollectionSpec:
    return CollectionSpec(
        name=LOG_PROFILES_COLLECTION,
        validator={
            "$jsonSchema": {
                "bsonType": "object",
                "required": ["log_type", "parser", "field_mapping", "query_templates", "services", "revision", "updated_at"],
                "properties": {
                    "log_type": {"bsonType": "string"},
                    "parser": {"enum": sorted(PARSERS)},
                    "services": {"bsonType": "array", "items": {"bsonType": "string"}},
                    "sample_records": {"bsonType": "array", "items": {"bsonType": "string"}},
                    "revision": {"bsonType": ["int", "long"], "minimum": 1},
                    "updated_at": {"bsonType": "date"},
                },
            }
        },
        indexes=(
            # Polling fallback of the registry watcher reads the newest updated_at.
            IndexSpec(keys=(("updated_at", -1),), name="updated_at"),
            IndexSpec(keys=(("services", 1),), name="services"),
        ),
    )


@dataclass(frozen=True)
class StoredProfile:
    profile: LogProfile
    services: tuple[str, ...]
    sample_records: tuple[str, ...]
    source: dict[str, Any]
    revision: int
    created_at: datetime
    updated_at: datetime


def profile_fields(profile: LogProfile) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "log_type": profile.log_type,
        "parser": profile.parser,
        "field_mapping": dict(profile.field_mapping),
        "severity_mapping": [[source, level] for source, level in profile.severity_mapping.items()],
        "query_templates": dict(profile.query_templates),
    }
    if profile.parser_expression is not None:
        fields["parser_expression"] = profile.parser_expression
    if profile.multiline is not None:
        fields["multiline"] = profile.multiline.as_dict()
    return fields


def stored_from_document(document: Mapping[str, Any]) -> StoredProfile:
    """Rebuild and re-validate a stored profile; raises LogProfileConfigurationError if broken."""
    mapping = {key: document[key] for key in _PROFILE_FIELDS if key in document}
    mapping["severity_mapping"] = {str(source): str(level) for source, level in document.get("severity_mapping", [])}
    return StoredProfile(
        profile=profile_from_mapping(mapping),
        services=tuple(document.get("services", [])),
        sample_records=tuple(document.get("sample_records", [])),
        source=dict(document.get("source", {})),
        revision=int(document["revision"]),
        created_at=document.get("created_at", document["updated_at"]),
        updated_at=document["updated_at"],
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


class LogProfileStore:
    def __init__(self, db: AsyncDatabase) -> None:
        self.collection = db[LOG_PROFILES_COLLECTION]

    async def list(self) -> list[StoredProfile]:
        return [stored_from_document(document) async for document in self.collection.find({}).sort("_id", 1)]

    async def get(self, log_type: str) -> Optional[StoredProfile]:
        document = await self.collection.find_one({"_id": log_type})
        return stored_from_document(document) if document else None

    async def create(
        self,
        profile: LogProfile,
        *,
        services: Iterable[str],
        sample_records: Iterable[str],
        source: Mapping[str, Any],
    ) -> StoredProfile:
        now = _now()
        document = {
            "_id": profile.log_type,
            **profile_fields(profile),
            "services": list(services),
            "sample_records": list(sample_records),
            "source": dict(source),
            "revision": 1,
            "created_at": now,
            "updated_at": now,
        }
        try:
            await self.collection.insert_one(document)
        except DuplicateKeyError as exc:
            raise LogProfileConflictError(f"log_type {profile.log_type!r} already exists") from exc
        return stored_from_document(document)

    async def update(
        self,
        profile: LogProfile,
        *,
        services: Iterable[str],
        sample_records: Iterable[str],
        source: Mapping[str, Any],
        expected_revision: int,
    ) -> StoredProfile:
        changes = {
            **profile_fields(profile),
            "services": list(services),
            "sample_records": list(sample_records),
            "source": dict(source),
            "updated_at": _now(),
        }
        update: dict[str, Any] = {"$set": changes, "$inc": {"revision": 1}}
        unset = {key: "" for key in _OPTIONAL_FIELDS if key not in changes}
        if unset:
            update["$unset"] = unset
        document = await self.collection.find_one_and_update(
            {"_id": profile.log_type, "revision": expected_revision},
            update,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            if await self.collection.count_documents({"_id": profile.log_type}, limit=1) == 0:
                raise LogProfileNotFoundError(profile.log_type)
            raise LogProfileConflictError(
                f"log_type {profile.log_type!r} changed since revision {expected_revision}; reload and retry"
            )
        return stored_from_document(document)

    async def delete(self, log_type: str) -> None:
        result = await self.collection.delete_one({"_id": log_type})
        if result.deleted_count == 0:
            raise LogProfileNotFoundError(log_type)

    async def bound_elsewhere(self, services: Iterable[str], *, exclude_log_type: str) -> dict[str, str]:
        """Services in ``services`` already bound to another stored profile → that log_type."""
        wanted = set(services)
        if not wanted:
            return {}
        conflicts: dict[str, str] = {}
        cursor = self.collection.find(
            {"services": {"$in": sorted(wanted)}, "_id": {"$ne": exclude_log_type}}, {"services": 1}
        )
        async for document in cursor:
            for service in document["services"]:
                if service in wanted:
                    conflicts[service] = document["_id"]
        return conflicts

    async def change_marker(self) -> tuple[Optional[datetime], int]:
        latest = await self.collection.find_one({}, {"updated_at": 1}, sort=[("updated_at", -1)])
        count = await self.collection.count_documents({})
        return (latest["updated_at"] if latest else None, count)
