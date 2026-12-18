"""MongoDB document mappings for AlertRecord."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def alert_to_document(alert: AlertRecord) -> dict[str, Any]:
    """Convert an AlertRecord domain entity into a MongoDB BSON document."""
    return {
        "_id": alert.id,
        "fingerprint": alert.fingerprint,
        "alert_name": alert.alert_name,
        "service": alert.service,
        "environment": alert.environment,
        "severity": alert.severity,
        "status": alert.status.value if isinstance(alert.status, AlertStatus) else str(alert.status),
        "starts_at": _ensure_utc(alert.starts_at),
        "ends_at": _ensure_utc(alert.ends_at),
        "received_at": _ensure_utc(alert.received_at),
        "version": int(alert.version),
        "last_seen_at": _ensure_utc(alert.last_seen_at),
        "content_hash": alert.content_hash,
        "labels": dict(alert.labels or {}),
        "annotations": dict(alert.annotations or {}),
    }


def alert_from_document(doc: dict[str, Any]) -> AlertRecord:
    """Reconstruct an AlertRecord domain entity from a MongoDB BSON document."""
    status_str = doc.get("status", "FIRING")
    status = AlertStatus(status_str) if status_str in AlertStatus._value2member_map_ else AlertStatus.FIRING
    return AlertRecord(
        id=doc["_id"],
        fingerprint=doc["fingerprint"],
        alert_name=doc["alert_name"],
        service=doc["service"],
        environment=doc["environment"],
        severity=doc["severity"],
        status=status,
        starts_at=_ensure_utc(doc["starts_at"]),
        ends_at=_ensure_utc(doc.get("ends_at")),
        labels=doc.get("labels", {}),
        annotations=doc.get("annotations", {}),
        received_at=_ensure_utc(doc.get("received_at")),
        version=int(doc.get("version", 1)),
        last_seen_at=_ensure_utc(doc.get("last_seen_at")),
        content_hash=doc.get("content_hash"),
    )
