"""Declarative MongoDB collections applied idempotently at deploy time.

TTL and validators are reconciled in place. Changes to index keys or other
options require a separately named index and an explicit migration.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import CollectionInvalid, OperationFailure

from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.platform_kernel.mongo_schema")
INDEX_OPTIONS_CONFLICT = 85


@dataclass(frozen=True)
class IndexSpec:
    keys: tuple[tuple[str, int | str], ...]
    name: str
    unique: bool = False
    options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # `keys=(("field", 1))` is a single pair, not a one-element tuple of pairs.
        if len(self.keys) == 2 and isinstance(self.keys[0], str):
            object.__setattr__(self, "keys", (tuple(self.keys),))
        for key in self.keys:
            if not (isinstance(key, tuple) and len(key) == 2 and isinstance(key[0], str)):
                raise ValueError(f"index {self.name}: keys must be (field, direction) pairs, got {self.keys!r}")


@dataclass(frozen=True)
class TimeSeriesSpec:
    time_field: str
    meta_field: str
    granularity: str = "seconds"


@dataclass(frozen=True)
class CollectionSpec:
    name: str
    indexes: tuple[IndexSpec, ...] = ()
    timeseries: TimeSeriesSpec | None = None
    expire_after_seconds: int | None = None
    validator: Mapping[str, Any] | None = None


async def ensure_schema(db: AsyncDatabase, specs: Iterable[CollectionSpec]) -> None:
    existing = set(await db.list_collection_names())
    for spec in specs:
        if spec.name in existing:
            await _reconcile(db, spec)
        else:
            await _create(db, spec)
            existing.add(spec.name)
        for index in spec.indexes:
            await _ensure_index(db, spec.name, index)
        logger.info(f"mongo_collection_ready name={spec.name}")


async def _create(db: AsyncDatabase, spec: CollectionSpec) -> None:
    options: dict[str, Any] = {}
    if spec.timeseries is not None:
        options["timeseries"] = {
            "timeField": spec.timeseries.time_field,
            "metaField": spec.timeseries.meta_field,
            "granularity": spec.timeseries.granularity,
        }
        if spec.expire_after_seconds is not None:
            options["expireAfterSeconds"] = spec.expire_after_seconds
    if spec.validator is not None:
        options["validator"] = dict(spec.validator)
        options["validationLevel"] = "moderate"
    try:
        await db.create_collection(spec.name, **options)
    except CollectionInvalid:
        # Another bootstrap process created it first.
        await _reconcile(db, spec)


async def _reconcile(db: AsyncDatabase, spec: CollectionSpec) -> None:
    changes: dict[str, Any] = {}
    if spec.timeseries is not None and spec.expire_after_seconds is not None:
        changes["expireAfterSeconds"] = spec.expire_after_seconds
    if spec.validator is not None:
        changes["validator"] = dict(spec.validator)
        changes["validationLevel"] = "moderate"
    if changes:
        await db.command({"collMod": spec.name, **changes})


async def _ensure_index(db: AsyncDatabase, collection: str, index: IndexSpec) -> None:
    try:
        await db[collection].create_index(
            list(index.keys), name=index.name, unique=index.unique, **dict(index.options),
        )
    except OperationFailure as exc:
        ttl = index.options.get("expireAfterSeconds")
        if exc.code != INDEX_OPTIONS_CONFLICT or ttl is None:
            raise
        existing = (await db[collection].index_information()).get(index.name)
        if existing is None or list(existing["key"]) != list(index.keys):
            raise
        # Code 85 can cover more than TTL drift. A TTL-only collMod must not
        # acknowledge an incompatible definition as successfully reconciled.
        actual = _non_ttl_options(existing)
        requested = _non_ttl_options({"unique": index.unique, **index.options})
        if actual != requested:
            raise
        await db.command({"collMod": collection, "index": {"name": index.name, "expireAfterSeconds": ttl}})


def _non_ttl_options(options: Mapping[str, Any]) -> dict[str, Any]:
    result = {
        key: value for key, value in options.items()
        if key not in {"key", "name", "v", "ns", "expireAfterSeconds"}
    }
    # MongoDB omits the false defaults when reporting index metadata.
    for flag in ("unique", "sparse", "hidden"):
        if result.get(flag) is False:
            result.pop(flag)
    return result
