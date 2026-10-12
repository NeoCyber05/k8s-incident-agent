"""Transaction-scoped live UI events for MongoDB."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any, Callable
import uuid

# Identity keys kept when a payload is too large; clients refetch by these.
MAX_NOTIFY_BYTES = 7_500
_REFERENCE_KEYS = ("run_id", "alert_id", "incident_id", "sequence")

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


async def publish_live_event(*args: Any, **kwargs: Any) -> None:
    """Queue or write a live UI event into MongoDB outbox_events."""
    if len(args) >= 3:
        db = args[0]
        session = args[1]
        event_name = args[2]
        payload = args[3] if len(args) > 3 else kwargs.get("payload", {})
        event_id = kwargs.get("event_id") or str(uuid.uuid4())

        now = datetime.now(timezone.utc)
        purge_at = now + timedelta(minutes=10)
        key = str(payload.get("id") or payload.get("incident_id") or payload.get("alert_id") or event_id)
        doc = {
            "_id": event_id,
            "topic": f"live.{event_name}",
            "partition_key": key,
            "payload": payload,
            "created_at": now,
            "published_at": now,
            "status": "published",
            "attempts": 1,
            "last_error": None,
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
            "purge_at": purge_at,
        }
        if hasattr(db, "outbox_events"):
            await db.outbox_events.insert_one(doc, session=session)
        elif _local_dispatch is not None:
            _local_dispatch(event_name, payload)
        return

    # Fallback in case legacy signature was called
    if len(args) >= 2 and _local_dispatch is not None:
        _local_dispatch(str(args[0]), args[1] if isinstance(args[1], dict) else {})
