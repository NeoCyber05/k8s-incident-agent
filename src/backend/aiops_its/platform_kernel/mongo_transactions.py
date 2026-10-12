"""Transaction helper executing operations inside a MongoDB multi-document transaction."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TypeVar

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.read_concern import ReadConcern
from pymongo.read_preferences import ReadPreference
from pymongo.write_concern import WriteConcern

T = TypeVar("T")


async def run_transaction(
    db: AsyncDatabase,
    callback: Callable[[AsyncClientSession], Awaitable[T]],
) -> T:
    """Execute callback within an asynchronous MongoDB transaction.

    Uses snapshot read concern, majority write concern, and primary read preference.
    Passes the session explicitly to the callback. Callbacks should be idempotent
    and contain no non-database side effects (HTTP, Telegram, LLM calls).
    """
    async with db.client.start_session() as session:
        return await session.with_transaction(
            callback,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )
