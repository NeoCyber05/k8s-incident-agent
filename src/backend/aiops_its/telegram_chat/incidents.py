"""Incident lookups shared by the Telegram worker and Guided Command Center."""

from __future__ import annotations

from typing import Any

from aiops_its.alerts.repository import AlertRepository
from aiops_its.notifications.telegram import is_its_alert
from aiops_its.platform_kernel.database_mongo import get_mongo_database


async def incident_is_its(session: Any, incident_id: str) -> bool:
    """An incident is ITS when any attached alert carries the ITS domain label."""
    db = session if hasattr(session, "incident_alerts") else get_mongo_database()
    alert_ids: list[str] = []
    if hasattr(db, "incident_alerts"):
        cursor = db.incident_alerts.find({"incident_id": str(incident_id)}, {"alert_id": 1})
        async for doc in cursor:
            aid = doc.get("alert_id")
            if aid:
                alert_ids.append(str(aid))

    alerts = AlertRepository(db)
    for alert_id in alert_ids:
        alert = await alerts.get_by_id(alert_id)
        if alert is not None and is_its_alert(alert):
            return True
    return False
