"""Failure frequency per ITS node for the live-map heatmap layer."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.its.topology import Topology

MAX_ALERT_ROWS = 5000


def aggregate_failures(topology: Topology, alert_labels: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Count ITS alerts per topology node and normalise to a 0-1 heat weight.

    Each item in ``alert_labels`` is expected to be the ``labels`` mapping of one
    alert record. Only ``domain: its`` labels are considered; labels resolving to
    a node outside the topology (or a node without geo coordinates) are ignored.
    Since callers typically source these labels from deduplicated alert records
    (one row per fingerprint), ``count`` reflects distinct firing alert records
    per node in the queried window, not raw alert events.
    """
    counts: Counter[str] = Counter()
    for labels in alert_labels:
        if str(labels.get("domain", "")).lower() != "its":
            continue
        node = topology.node_for_labels(labels)
        if node is not None and node.geo is not None:
            counts[node.id] += 1
    peak = max(counts.values(), default=0)
    points = []
    for node_id, count in counts.most_common():
        geo = topology.node(node_id).geo
        points.append(
            {"node_id": node_id, "lat": geo.lat, "lon": geo.lon, "count": count, "weight": round(count / peak, 3)}
        )
    return points


async def failure_heatmap(session: AsyncSession, topology: Topology, *, hours: int) -> dict[str, Any]:
    """Failure heatmap points for ITS nodes over the trailing ``hours`` window."""
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = await session.scalars(
        select(AlertRecordModel.labels)
        .where(AlertRecordModel.starts_at >= since)
        .order_by(AlertRecordModel.starts_at.desc())
        .limit(MAX_ALERT_ROWS)
    )
    return {"window_hours": hours, "points": aggregate_failures(topology, rows.all())}
