"""Transaction-scoped live UI events.

PostgreSQL: pg_notify on LIVE_EVENT_CHANNEL, delivered on commit to every
process (the API relays it to SSE). Other dialects: dispatched in-process after
commit, which keeps single-process tests end-to-end.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.platform_kernel.config import settings

# PostgreSQL rejects NOTIFY payloads of 8000 bytes or more.
MAX_NOTIFY_BYTES = 7_500
# Identity keys kept when a payload is too large; clients refetch by these.
_REFERENCE_KEYS = ("run_id", "alert_id", "incident_id", "sequence")
_PENDING_KEY = "aiops_live_events_pending"
_LISTENERS_REGISTERED_KEY = "aiops_live_events_listeners_registered"

LocalDispatch = Callable[[str, dict[str, Any]], None]
_local_dispatch: LocalDispatch | None = None


def set_local_dispatch(dispatch: LocalDispatch | None) -> None:
    global _local_dispatch
    _local_dispatch = dispatch


def encode_envelope(event_name: str, payload: dict[str, Any]) -> str:
    envelope = json.dumps({"event": event_name, "payload": payload}, default=str, separators=(",", ":"))
    if len(envelope.encode("utf-8")) <= MAX_NOTIFY_BYTES:
        return envelope
    reference = {key: payload[key] for key in _REFERENCE_KEYS if key in payload}
    reference["truncated"] = True
    return json.dumps({"event": event_name, "payload": reference}, separators=(",", ":"))


def decode_envelope(raw: str) -> tuple[str, dict[str, Any]] | None:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("event"), str):
        return None
    payload = data.get("payload")
    return data["event"], payload if isinstance(payload, dict) else {}


def _flush_local(sync_session: Any) -> None:
    pending = sync_session.info.pop(_PENDING_KEY, None)
    if not pending or _local_dispatch is None:
        return
    for event_name, payload in pending:
        _local_dispatch(event_name, payload)


def _drop_local(sync_session: Any) -> None:
    sync_session.info.pop(_PENDING_KEY, None)


async def publish_live_event(session: AsyncSession, event_name: str, payload: dict[str, Any]) -> None:
    """Queue a live event that is delivered only if the surrounding transaction commits."""
    connection = await session.connection()
    if connection.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": settings.LIVE_EVENT_CHANNEL, "payload": encode_envelope(event_name, payload)},
        )
        return
    sync_session = session.sync_session
    pending = sync_session.info.setdefault(_PENDING_KEY, [])
    # Register the flush/drop listeners exactly once per underlying Session
    # instance. `once=True` cannot be used here: SQLAlchemy's event registry
    # keys registrations by (target, identifier, fn) and refuses to re-attach
    # the same function to the same target once it has already fired, so a
    # second batch of events queued after a SAVEPOINT (nested transaction)
    # commit would otherwise never be delivered on the real outer commit.
    # `_flush_local`/`_drop_local` are idempotent no-ops when there is nothing
    # pending, so a permanent listener is safe.
    if not sync_session.info.get(_LISTENERS_REGISTERED_KEY):
        sync_session.info[_LISTENERS_REGISTERED_KEY] = True
        event.listen(sync_session, "after_commit", _flush_local)
        event.listen(sync_session, "after_rollback", _drop_local)
    pending.append((event_name, json.loads(encode_envelope(event_name, payload))["payload"]))
