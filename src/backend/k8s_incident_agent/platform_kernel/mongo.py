"""Process-wide MongoDB client (PyMongo async API).

The client connects lazily on first use, so building it never blocks startup.
Datetimes come back timezone-aware (UTC); store them as ``datetime``, never epoch floats.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.platform_kernel.config import settings

_client: AsyncMongoClient | None = None


def create_client(uri: str | None = None) -> AsyncMongoClient:
    return AsyncMongoClient(
        uri or settings.MONGODB_URI,
        tz_aware=True,
        uuidRepresentation="standard",
        serverSelectionTimeoutMS=settings.MONGODB_SERVER_SELECTION_TIMEOUT_MS,
        appname="k8s-incident-agent",
    )


def get_mongo_client() -> AsyncMongoClient:
    global _client
    if _client is None:
        _client = create_client()
    return _client


def get_mongo_database() -> AsyncDatabase:
    """FastAPI dependency and service entry point; tests override it with a throwaway database."""
    return get_mongo_client()[settings.MONGODB_DATABASE]


async def close_mongo_client() -> None:
    global _client
    if _client is not None:
        client, _client = _client, None
        await client.close()


def _is_mongo_handle(target: object) -> bool:
    # AsyncDatabase.__getattr__ turns any attribute into a collection, so
    # hasattr(db, "commit") is True and calling it raises TypeError.
    return isinstance(target, AsyncDatabase)


async def commit_unit(session: object) -> None:
    """Commit a legacy SQL-style unit of work; MongoDB writes are already durable."""
    if session is None or _is_mongo_handle(session):
        return
    commit = getattr(session, "commit", None)
    if commit is not None:
        await commit()


async def rollback_unit(session: object) -> None:
    """Roll back a legacy SQL-style unit of work; a no-op for MongoDB handles."""
    if session is None or _is_mongo_handle(session):
        return
    rollback = getattr(session, "rollback", None)
    if rollback is not None:
        await rollback()


@asynccontextmanager
async def open_db(target: Any) -> AsyncIterator[Any]:
    """Yield a database handle from whatever a service was constructed with.

    Services accept an ``AsyncDatabase`` directly or a factory (plain callable,
    coroutine function, or async-context-manager factory). Calling an
    ``AsyncDatabase`` raises TypeError, so never write ``target()`` blindly.
    """
    if target is None:
        yield get_mongo_database()
        return
    if _is_mongo_handle(target):
        yield target
        return
    produced = target()
    if hasattr(produced, "__aenter__"):
        async with produced as handle:
            yield handle
    elif hasattr(produced, "__await__"):
        yield await produced
    else:
        yield produced
