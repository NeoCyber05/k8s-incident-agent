"""Time-window tools: metric history and collector state-transition events.

Both go through the configured query templates (``config/metric_queries.yaml``
and the ``its_device_json`` log profile), so the model picks a named metric
instead of writing PromQL or LogQL.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import Field

from aiops_its.agent.tools.base import ToolResult
from aiops_its.agent.tools.its.base import NODE_ID_FIELD, ItsTopologyTool, StrictArgs
from aiops_its.its.topology import Topology
from aiops_its.rca.evidence import LokiEvidenceClient, PrometheusEvidenceClient

BUILTIN_METRICS = ("availability", "power", "ups_battery", "temperature", "fan", "poe", "bitrate", "frame_drop")
CUSTOM_PREFIX = "custom:"
CUSTOM_TEMPLATE = "its_device_metric"

# Metric query template per node kind and metric (config/metric_queries.yaml).
METRIC_TEMPLATES: dict[str, dict[str, str]] = {
    "cabinet": {
        "power": "its_cabinet_power",
        "ups_battery": "its_cabinet_ups",
        "temperature": "its_cabinet_temperature",
        "fan": "its_cabinet_fan",
    },
    "switch": {"availability": "its_switch_availability"},
    "uplink": {"availability": "its_uplink_availability"},
    "device": {
        "availability": "its_device_availability",
        "poe": "its_device_poe",
        "bitrate": "its_camera_bitrate",
        "frame_drop": "its_camera_frame_drop",
    },
}
# 0/1 state metrics, summarised as transitions rather than min/max.
STATE_METRICS = frozenset({"availability", "power"})
DEVICE_EVENTS_TEMPLATE = "its_device_events"
DEVICE_EVENTS_LOG_TYPE = "its_device_json"

_DURATION_FIELD = Field(default=30, ge=5, le=360, description="Look-back window in minutes.")


class QueryItsMetricHistoryArgs(StrictArgs):
    node_id: str = NODE_ID_FIELD
    metric: str = Field(
        pattern=r"^(availability|power|ups_battery|temperature|fan|poe|bitrate|frame_drop|custom:[a-z][a-z0-9_]{0,47})$",
        description="cabinet: power, ups_battery, temperature, fan; switch/uplink: availability; "
        "device: availability, poe, bitrate (cameras), frame_drop (cameras), or custom:<key> for a metric "
        "declared in the device type catalog (inspect_its_field_state lists them).",
    )
    duration_minutes: int = _DURATION_FIELD


class QueryItsDeviceEventsArgs(StrictArgs):
    node_id: str = NODE_ID_FIELD
    duration_minutes: int = _DURATION_FIELD


def _window(duration_minutes: int) -> tuple[datetime, datetime]:
    end = datetime.now(timezone.utc)
    return end - timedelta(minutes=duration_minutes), end


def summarize_series(values: list[dict[str, float]], *, state: bool) -> dict[str, Any]:
    """Compact, model-readable shape of one series (first/last/min/max or state flips)."""
    points = [item["value"] for item in values]
    summary: dict[str, Any] = {"samples": len(points), "first": points[0], "last": points[-1]}
    if state:
        changes = [
            {"at": datetime.fromtimestamp(current["timestamp"], tz=timezone.utc).isoformat(), "to": current["value"]}
            for previous, current in zip(values, values[1:], strict=False)
            if previous["value"] != current["value"]
        ]
        summary["transitions"] = len(changes)
        summary["changes"] = changes[-10:]
        summary["up_ratio"] = round(sum(1 for point in points if point >= 1) / len(points), 3)
    else:
        summary["min"] = min(points)
        summary["max"] = max(points)
    return summary


class QueryItsMetricHistoryTool(ItsTopologyTool):
    name = "query_its_metric_history"
    description = (
        "History of one ITS field metric for one node over a time window: min/max/first/last for gauges "
        "(temperature, UPS battery, bitrate), transitions and up-ratio for states (availability, mains power). "
        "Use it to see when a fault started, whether a device is flapping, or how fast a value is drifting."
    )
    args_schema = QueryItsMetricHistoryArgs

    def __init__(self, *, topology: Topology | None = None, prom_client: PrometheusEvidenceClient | None = None):
        super().__init__(topology=topology)
        self._prom_client = prom_client

    @property
    def prom_client(self) -> PrometheusEvidenceClient:
        if self._prom_client is None:
            self._prom_client = PrometheusEvidenceClient()
        return self._prom_client

    async def execute(self, **kwargs: Any) -> ToolResult:
        node_id: str = kwargs["node_id"]
        metric: str = kwargs["metric"]
        if unknown := self._unknown_nodes([node_id]):
            return unknown
        node = self.topology.node(node_id)
        params = {"service": node_id}
        if metric.startswith(CUSTOM_PREFIX):
            key = metric[len(CUSTOM_PREFIX):]
            spec = node.type_spec
            template_id = CUSTOM_TEMPLATE if spec is not None and spec.metric(key) is not None else None
            params["metric_key"] = key
            declared = [f"{CUSTOM_PREFIX}{item.key}" for item in spec.metrics] if spec is not None else []
            available_list = [*METRIC_TEMPLATES.get(node.kind, {}), *declared]
        else:
            template_id = METRIC_TEMPLATES.get(node.kind, {}).get(metric)
            available_list = list(METRIC_TEMPLATES.get(node.kind, {}))
        if template_id is None:
            available = ", ".join(available_list) or "none"
            return ToolResult(
                status="error",
                summary=f"Metric '{metric}' does not apply to {node.kind} {node_id}. Available: {available}.",
                error="MetricNotApplicable",
            )

        start, end = _window(kwargs["duration_minutes"])
        items = await self.prom_client.query(template_id, params, start, end)
        series = [entry for item in items for entry in item.parsed if entry.get("values")]
        if not series:
            return ToolResult(
                status="empty",
                summary=f"No {metric} samples for {node_id} in the last {kwargs['duration_minutes']} minutes.",
                data={"node_id": node_id, "metric": metric},
            )

        summaries = [summarize_series(entry["values"], state=metric in STATE_METRICS) for entry in series]
        return ToolResult(
            status="success",
            summary=self._summarize(node_id, metric, summaries[0]),
            data={
                "node_id": node_id,
                "metric": metric,
                "window": {"start": start.isoformat(), "end": end.isoformat()},
                "series": summaries,
            },
            evidence_items=items,
        )

    @staticmethod
    def _summarize(node_id: str, metric: str, series: dict[str, Any]) -> str:
        if "transitions" in series:
            return (
                f"{node_id} {metric}: {series['transitions']} transition(s), up {series['up_ratio'] * 100:.0f}% "
                f"of samples, now {series['last']:g}."
            )
        return (
            f"{node_id} {metric}: {series['first']:g} -> {series['last']:g} "
            f"(min {series['min']:g}, max {series['max']:g})."
        )


class QueryItsDeviceEventsTool(ItsTopologyTool):
    name = "query_its_device_events"
    description = (
        "Timeline of state-transition events the ITS collector logged for a node (device down/up, mains "
        "lost/restored, UPS low, overheating, switch or uplink down). For a cabinet it also returns the events "
        "of every device behind it. Use it to order what failed first."
    )
    args_schema = QueryItsDeviceEventsArgs

    def __init__(self, *, topology: Topology | None = None, loki_client: LokiEvidenceClient | None = None):
        super().__init__(topology=topology)
        self._loki_client = loki_client

    @property
    def loki_client(self) -> LokiEvidenceClient:
        if self._loki_client is None:
            self._loki_client = LokiEvidenceClient()
        return self._loki_client

    async def execute(self, **kwargs: Any) -> ToolResult:
        node_id: str = kwargs["node_id"]
        if unknown := self._unknown_nodes([node_id]):
            return unknown
        if self.topology.node(node_id).kind == "site":
            return ToolResult(
                status="error",
                summary=f"{node_id} is a site; query a cabinet, switch, uplink or device instead.",
                error="SiteNotSupported",
            )

        start, end = _window(kwargs["duration_minutes"])
        items = await self.loki_client.query(
            DEVICE_EVENTS_TEMPLATE, {"service": node_id}, start, end, log_type=DEVICE_EVENTS_LOG_TYPE
        )
        if not items:
            return ToolResult(
                status="empty",
                summary=f"No collector events for {node_id} in the last {kwargs['duration_minutes']} minutes.",
                data={"node_id": node_id, "events": []},
            )
        events = sorted(
            (
                {
                    "timestamp": record.get("timestamp"),
                    "severity": record.get("severity"),
                    "event": record.get("event_type"),
                    "node_id": (record.get("attributes") or {}).get("device_id"),
                    "message": record.get("message"),
                }
                for item in items
                for record in item.parsed
            ),
            key=lambda event: str(event["timestamp"]),
        )
        first = f" First: {events[0]['timestamp']} {events[0]['event']} ({events[0]['node_id']})." if events else ""
        return ToolResult(
            status="success",
            summary=f"{len(events)} collector event(s) for {node_id} in the last "
            f"{kwargs['duration_minutes']} minutes.{first}",
            data={"node_id": node_id, "events": events},
            evidence_items=items,
        )
