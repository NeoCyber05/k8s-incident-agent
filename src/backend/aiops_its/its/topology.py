"""Validated ITS field topology and deterministic graph queries.

The topology file is the single source of truth for which field devices depend
on which cabinet, switch and uplink. Correlation, inhibition, blast radius and
RCA context are all derived from it, so no component hard-codes device IDs.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import re
from typing import Any, Literal

import yaml

from aiops_its.its.catalog import DeviceTypeSpec, FailureEffect, TopologyConfigurationError, parse_device_types
from aiops_its.platform_kernel.config import settings

NodeKind = Literal["site", "uplink", "cabinet", "switch", "device"]
EdgeRelation = Literal["contains", "power", "network"]
DeviceType = str  # a code from the device-type catalog

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

TelemetrySource = Literal["simulator", "real"]
TELEMETRY_SOURCES: tuple[str, ...] = ("simulator", "real")
DEFAULT_TELEMETRY_SOURCE: TelemetrySource = "simulator"

# Alert label keys that identify a topology node, most specific first.
NODE_LABEL_KEYS: tuple[str, ...] = ("device_id", "switch_id", "uplink_id", "cabinet_id", "site")

# Alert/metric label that carries the ID of a node of each kind.
LABEL_KEY_BY_KIND: dict[str, str] = {
    "device": "device_id",
    "switch": "switch_id",
    "uplink": "uplink_id",
    "cabinet": "cabinet_id",
    "site": "site",
}

PUBLIC_NODE_ATTRIBUTES: tuple[str, ...] = (
    "model",
    "heading",
    "installed_at",
    "switch_port",
    "route",
    "power_feed",
    "kind",
    "provider",
    "telemetry_source",
)


@dataclass(frozen=True)
class GeoPoint:
    lat: float
    lon: float


@dataclass(frozen=True)
class TopologyNode:
    id: str
    kind: NodeKind
    site_id: str
    parents: tuple[str, ...] = ()
    display_name: str | None = None
    geo: GeoPoint | None = None
    device_type: str | None = None
    type_spec: DeviceTypeSpec | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def as_public_dict(self) -> dict[str, Any]:
        """Operator-facing view; internal attributes (baselines, UPS sizing) stay private."""
        data = {
            "id": self.id,
            "kind": self.kind,
            "site": self.site_id,
            "parents": list(self.parents),
            "display_name": self.display_name,
            "device_type": self.device_type,
            "geo": {"lat": self.geo.lat, "lon": self.geo.lon} if self.geo else None,
            "attributes": {
                key: str(self.attributes[key]) for key in PUBLIC_NODE_ATTRIBUTES if key in self.attributes
            },
        }
        if self.type_spec is not None:
            data["type"] = self.type_spec.as_public_dict()
        return data

    @property
    def family(self) -> str | None:
        """Catalog family for a device; infrastructure nodes have no family."""
        return self.type_spec.family if self.type_spec is not None else None


@dataclass(frozen=True)
class TopologyEdge:
    """The state a child suffers when its parent fails."""

    parent: str
    child: str
    relation: EdgeRelation
    effect: FailureEffect


def _derive_edges(nodes: Mapping[str, TopologyNode]) -> tuple[TopologyEdge, ...]:
    edges: list[TopologyEdge] = []
    for node in nodes.values():
        for parent_id in node.parents:
            parent = nodes[parent_id]
            if parent.kind == "site":
                edges.append(TopologyEdge(parent_id, node.id, "contains", "down"))
            elif parent.kind == "cabinet":
                edges.append(TopologyEdge(parent_id, node.id, "power", "down"))
            elif parent.kind == "uplink":
                edges.append(TopologyEdge(parent_id, node.id, "network", "unreachable"))
            elif parent.kind == "switch":
                effect = node.type_spec.switch_loss_effect if node.type_spec is not None else "down"
                edges.append(TopologyEdge(parent_id, node.id, "network", effect))
                if effect == "unreachable":
                    # This device has a separate power feed from the switch's cabinet.
                    for cabinet_id in parent.parents:
                        if nodes[cabinet_id].kind == "cabinet":
                            edges.append(TopologyEdge(cabinet_id, node.id, "power", "down"))
    return tuple(sorted(edges, key=lambda edge: (edge.child, edge.parent, edge.relation)))


@dataclass(frozen=True)
class BlastRadius:
    root_id: str
    root_kind: NodeKind
    devices: tuple[str, ...]
    down_devices: tuple[str, ...]
    unreachable_devices: tuple[str, ...]
    switches: tuple[str, ...]
    cabinets: tuple[str, ...]
    sites: tuple[str, ...]
    geo_bbox: tuple[float, float, float, float] | None  # (min_lat, min_lon, max_lat, max_lon)

    def as_dict(self) -> dict[str, Any]:
        return {
            "root_id": self.root_id,
            "root_kind": self.root_kind,
            "devices": list(self.devices),
            "down_devices": list(self.down_devices),
            "unreachable_devices": list(self.unreachable_devices),
            "switches": list(self.switches),
            "cabinets": list(self.cabinets),
            "sites": list(self.sites),
            "geo_bbox": list(self.geo_bbox) if self.geo_bbox else None,
        }


class Topology:
    """Immutable dependency graph of ITS field infrastructure."""

    def __init__(
        self,
        nodes: Mapping[str, TopologyNode],
        device_types: Mapping[str, DeviceTypeSpec] | None = None,
    ) -> None:
        self._nodes = dict(nodes)
        self._device_types = dict(device_types or {})
        children: dict[str, list[str]] = {node_id: [] for node_id in self._nodes}
        for node in self._nodes.values():
            for parent in node.parents:
                children[parent].append(node.id)
        self._children = {key: tuple(sorted(value)) for key, value in children.items()}
        self._edges = _derive_edges(self._nodes)
        out_edges: dict[str, list[TopologyEdge]] = {node_id: [] for node_id in self._nodes}
        for edge in self._edges:
            out_edges[edge.parent].append(edge)
        self._out_edges = {key: tuple(value) for key, value in out_edges.items()}
        # Graph structure is immutable; inventory edits construct a new Topology.
        # Keep caches on this instance so replaced graphs cannot reuse old paths.
        self._ancestor_cache: dict[str, tuple[str, ...]] = {}
        self._cabinet_cache: dict[str, str | None] = {}

    @property
    def device_types(self) -> dict[str, DeviceTypeSpec]:
        return dict(self._device_types)

    # -- lookup -----------------------------------------------------------

    def __contains__(self, node_id: object) -> bool:
        return node_id in self._nodes

    def node(self, node_id: str) -> TopologyNode:
        try:
            return self._nodes[node_id]
        except KeyError:
            raise KeyError(f"unknown ITS topology node {node_id!r}") from None

    def get(self, node_id: str | None) -> TopologyNode | None:
        if not node_id:
            return None
        return self._nodes.get(node_id)

    def nodes(self, kind: NodeKind | None = None) -> list[TopologyNode]:
        items = sorted(self._nodes.values(), key=lambda node: node.id)
        return [node for node in items if kind is None or node.kind == kind]

    def devices(self) -> list[TopologyNode]:
        return self.nodes("device")

    def telemetry_source(self, node_id: str) -> str:
        """Which collector owns a node's telemetry: the simulator or the real field gateway."""
        site = self._nodes.get(self.site_of(node_id))
        source = site.attributes.get("telemetry_source") if site is not None else None
        return str(source or DEFAULT_TELEMETRY_SOURCE)

    def sites_by_source(self, source: str) -> list[str]:
        return [node.id for node in self.nodes("site") if self.telemetry_source(node.id) == source]

    def restricted_to_source(self, source: str) -> "Topology":
        """Sub-topology of the sites one collector owns (whole sites, so the graph stays closed)."""
        sites = set(self.sites_by_source(source))
        if len(sites) == len(self.nodes("site")):
            return self
        return Topology(
            {key: node for key, node in self._nodes.items() if node.site_id in sites},
            self._device_types,
        )

    def node_for_labels(self, labels: Mapping[str, Any]) -> TopologyNode | None:
        """Resolve the most specific topology node named by alert labels."""
        for key in NODE_LABEL_KEYS:
            value = labels.get(key)
            if value is None:
                continue
            node = self._nodes.get(str(value).strip())
            if node is not None:
                return node
        return None

    # -- traversal --------------------------------------------------------

    def edges(self) -> tuple[TopologyEdge, ...]:
        return self._edges

    def impact(self, node_ids: str | Iterable[str]) -> dict[str, FailureEffect]:
        """States reached by failures; down overrides unreachable on any path."""
        roots = [node_ids] if isinstance(node_ids, str) else list(node_ids)
        for root in roots:
            self.node(root)
        state: dict[str, FailureEffect] = {root: "down" for root in roots}
        queue: deque[str] = deque(roots)
        while queue:
            current = queue.popleft()
            for edge in self._out_edges[current]:
                effect: FailureEffect = (
                    "down" if state[current] == "down" and edge.effect == "down" else "unreachable"
                )
                previous = state.get(edge.child)
                if previous == "down" or previous == effect:
                    continue
                state[edge.child] = effect
                queue.append(edge.child)
        return state

    def parents(self, node_id: str) -> tuple[str, ...]:
        return self.node(node_id).parents

    def children(self, node_id: str) -> tuple[str, ...]:
        self.node(node_id)
        return self._children[node_id]

    def ancestors(self, node_id: str) -> list[str]:
        """All upstream dependencies, nearest first (BFS order, deterministic)."""
        if node_id not in self._ancestor_cache:
            self._ancestor_cache[node_id] = tuple(self._walk(node_id, self.parents))
        # Callers can mutate their result without changing subsequent traversals.
        return list(self._ancestor_cache[node_id])

    def descendants(self, node_id: str) -> list[str]:
        """All downstream dependents, nearest first (BFS order, deterministic)."""
        return self._walk(node_id, self.children)

    def is_ancestor(self, ancestor_id: str, node_id: str) -> bool:
        return ancestor_id in self.ancestors(node_id)

    def depth(self, node_id: str) -> int:
        """Longest path length to a root; larger means further downstream."""
        node = self.node(node_id)
        if not node.parents:
            return 0
        return 1 + max(self.depth(parent) for parent in node.parents)

    def cabinet_of(self, node_id: str) -> str | None:
        if node_id in self._cabinet_cache:
            return self._cabinet_cache[node_id]
        node = self.node(node_id)
        if node.kind == "cabinet":
            self._cabinet_cache[node_id] = node.id
            return node.id
        for ancestor in self.ancestors(node_id):
            if self._nodes[ancestor].kind == "cabinet":
                self._cabinet_cache[node_id] = ancestor
                return ancestor
        self._cabinet_cache[node_id] = None
        return None

    def site_of(self, node_id: str) -> str:
        return self.node(node_id).site_id

    def _walk(self, node_id: str, step) -> list[str]:
        self.node(node_id)
        seen: set[str] = {node_id}
        order: list[str] = []
        queue: deque[str] = deque(step(node_id))
        while queue:
            current = queue.popleft()
            if current in seen:
                continue
            seen.add(current)
            order.append(current)
            queue.extend(step(current))
        return order

    # -- impact -----------------------------------------------------------

    def blast_radius(self, node_ids: str | Iterable[str]) -> BlastRadius:
        """Deterministic impact set for one or more failed nodes."""
        roots = [node_ids] if isinstance(node_ids, str) else list(node_ids)
        if not roots:
            raise ValueError("blast radius requires at least one node")
        states = self.impact(roots)
        impacted = set(states)
        nodes = [self._nodes[node_id] for node_id in impacted]

        def ids(kind: NodeKind) -> tuple[str, ...]:
            return tuple(sorted(node.id for node in nodes if node.kind == kind))

        sites = tuple(sorted({node.site_id for node in nodes}))
        points = [node.geo for node in nodes if node.geo is not None and node.kind != "site"]
        if not points:
            points = [self._nodes[site].geo for site in sites if self._nodes[site].geo is not None]
        bbox = None
        if points:
            bbox = (
                min(point.lat for point in points),
                min(point.lon for point in points),
                max(point.lat for point in points),
                max(point.lon for point in points),
            )
        first = self._nodes[roots[0]]
        return BlastRadius(
            root_id=",".join(sorted(roots)),
            root_kind=first.kind,
            devices=ids("device"),
            down_devices=tuple(sorted(n.id for n in nodes if n.kind == "device" and states[n.id] == "down")),
            unreachable_devices=tuple(
                sorted(n.id for n in nodes if n.kind == "device" and states[n.id] == "unreachable")
            ),
            switches=ids("switch"),
            cabinets=ids("cabinet"),
            sites=sites,
            geo_bbox=bbox,
        )

    def subgraph_lines(self, node_id: str) -> list[str]:
        """Human/LLM readable dependency context: ancestors, the node, siblings."""
        node = self.node(node_id)
        lines = [f"Node: {_describe(node)}"]
        ancestors = self.ancestors(node_id)
        if ancestors:
            lines.append("Upstream dependencies (nearest first):")
            lines.extend(f"  - {_describe(self._nodes[item])}" for item in ancestors)
        siblings = sorted(
            {
                child
                for parent in node.parents
                for child in self.children(parent)
                if child != node_id and self._nodes[child].kind == node.kind
            }
        )
        if siblings:
            lines.append("Siblings sharing an upstream dependency:")
            lines.extend(f"  - {_describe(self._nodes[item])}" for item in siblings)
        descendants = self.descendants(node_id)
        if descendants:
            lines.append("Downstream dependents:")
            lines.extend(f"  - {_describe(self._nodes[item])}" for item in descendants)
        states = self.impact(node_id)
        down = sorted(key for key, value in states.items() if value == "down" and key != node_id)
        unreachable = sorted(key for key, value in states.items() if value == "unreachable")
        if down or unreachable:
            lines.append(
                f"If this node fails: down={', '.join(down) or '-'}; "
                f"unreachable (still running)={', '.join(unreachable) or '-'}"
            )
        return lines


def _describe(node: TopologyNode) -> str:
    parts = [f"{node.id} [{node.kind}"]
    if node.device_type:
        parts[-1] += f"/{node.device_type}"
    parts[-1] += "]"
    if node.display_name:
        parts.append(node.display_name)
    heading = node.attributes.get("heading")
    if heading:
        parts.append(f"hướng {heading}")
    if node.kind != "site":
        parts.append(f"site={node.site_id}")
    return " ".join(parts)


# -- loading ---------------------------------------------------------------


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TopologyConfigurationError(f"{where} must be a mapping")
    return {str(key): child for key, child in value.items()}


def _node_id(value: Any, where: str) -> str:
    text = str(value).strip() if value is not None else ""
    if not _ID_RE.fullmatch(text):
        raise TopologyConfigurationError(f"{where}: invalid node id {value!r}")
    return text


def _geo(value: Any, where: str) -> GeoPoint | None:
    if value is None:
        return None
    data = _mapping(value, where)
    try:
        lat = float(data["lat"])
        lon = float(data["lon"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TopologyConfigurationError(f"{where} requires numeric lat and lon") from exc
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise TopologyConfigurationError(f"{where} is out of range")
    return GeoPoint(lat=lat, lon=lon)


def parse_topology(document: Any) -> Topology:
    root = _mapping(document, "topology")
    sites = _mapping(root.get("sites"), "sites")
    devices = _mapping(root.get("devices"), "devices")
    device_types = parse_device_types(root.get("device_types"))
    if not sites:
        raise TopologyConfigurationError("topology must define at least one site")

    nodes: dict[str, TopologyNode] = {}
    device_parent: dict[str, str] = {}

    def add(node: TopologyNode) -> None:
        if node.id in nodes:
            raise TopologyConfigurationError(f"duplicate topology node id {node.id!r}")
        nodes[node.id] = node

    for raw_site_id, raw_site in sites.items():
        site_id = _node_id(raw_site_id, "sites")
        site = _mapping(raw_site, f"site {site_id}")
        site_attributes: dict[str, Any] = {"route": site.get("route")} if site.get("route") else {}
        telemetry_source = site.get("telemetry_source")
        if telemetry_source is not None:
            if telemetry_source not in TELEMETRY_SOURCES:
                raise TopologyConfigurationError(
                    f"site {site_id}.telemetry_source must be one of {list(TELEMETRY_SOURCES)}"
                )
            site_attributes["telemetry_source"] = telemetry_source
        add(
            TopologyNode(
                id=site_id,
                kind="site",
                site_id=site_id,
                display_name=str(site.get("display_name") or site_id),
                geo=_geo(site.get("geo"), f"site {site_id}.geo"),
                attributes=site_attributes,
            )
        )
        uplinks = _mapping(site.get("uplinks"), f"site {site_id}.uplinks")
        for raw_uplink_id, raw_uplink in uplinks.items():
            uplink_id = _node_id(raw_uplink_id, f"site {site_id}.uplinks")
            add(
                TopologyNode(
                    id=uplink_id,
                    kind="uplink",
                    site_id=site_id,
                    parents=(site_id,),
                    attributes=_mapping(raw_uplink, f"uplink {uplink_id}"),
                )
            )
        cabinets = _mapping(site.get("cabinets"), f"site {site_id}.cabinets")
        for raw_cabinet_id, raw_cabinet in cabinets.items():
            cabinet_id = _node_id(raw_cabinet_id, f"site {site_id}.cabinets")
            cabinet = _mapping(raw_cabinet, f"cabinet {cabinet_id}")
            add(
                TopologyNode(
                    id=cabinet_id,
                    kind="cabinet",
                    site_id=site_id,
                    parents=(site_id,),
                    geo=_geo(cabinet.get("geo"), f"cabinet {cabinet_id}.geo"),
                    attributes={
                        key: value
                        for key, value in cabinet.items()
                        if key not in {"switches", "geo"}
                    },
                )
            )
            switches = _mapping(cabinet.get("switches"), f"cabinet {cabinet_id}.switches")
            for raw_switch_id, raw_switch in switches.items():
                switch_id = _node_id(raw_switch_id, f"cabinet {cabinet_id}.switches")
                switch = _mapping(raw_switch, f"switch {switch_id}")
                parents = [cabinet_id]
                uplink = switch.get("uplink")
                if uplink is not None:
                    uplink_id = _node_id(uplink, f"switch {switch_id}.uplink")
                    if uplink_id not in uplinks:
                        raise TopologyConfigurationError(
                            f"switch {switch_id} references uplink {uplink_id!r} not declared in site {site_id}"
                        )
                    parents.append(uplink_id)
                add(
                    TopologyNode(
                        id=switch_id,
                        kind="switch",
                        site_id=site_id,
                        parents=tuple(parents),
                        geo=nodes[cabinet_id].geo,
                        # probe_host/probe_port etc. for real collectors; never public (see PUBLIC_NODE_ATTRIBUTES).
                        attributes={
                            key: value for key, value in switch.items() if key not in {"uplink", "ports"}
                        },
                    )
                )
                ports = _mapping(switch.get("ports"), f"switch {switch_id}.ports")
                for port, raw_device in ports.items():
                    device_id = _node_id(raw_device, f"switch {switch_id}.ports.{port}")
                    if device_id in device_parent:
                        raise TopologyConfigurationError(
                            f"device {device_id} is attached to more than one switch port"
                        )
                    device_parent[device_id] = f"{switch_id}:{port}"

    for raw_device_id, raw_device in devices.items():
        device_id = _node_id(raw_device_id, "devices")
        device = _mapping(raw_device, f"device {device_id}")
        attachment = device_parent.pop(device_id, None)
        if attachment is None:
            raise TopologyConfigurationError(f"device {device_id} is not attached to any switch port")
        switch_id, port = attachment.split(":", 1)
        device_type = str(device.get("type", "")).strip()
        if device_type not in device_types:
            raise TopologyConfigurationError(
                f"device {device_id} type must be one of {sorted(device_types)}"
            )
        add(
            TopologyNode(
                id=device_id,
                kind="device",
                site_id=nodes[switch_id].site_id,
                parents=(switch_id,),
                display_name=device.get("display_name"),
                geo=_geo(device.get("geo"), f"device {device_id}.geo"),
                device_type=device_type,
                type_spec=device_types[device_type],
                attributes={
                    **{key: value for key, value in device.items() if key not in {"type", "geo", "display_name"}},
                    "switch_port": port,
                },
            )
        )

    if device_parent:
        raise TopologyConfigurationError(
            f"switch ports reference undeclared devices: {sorted(device_parent)}"
        )
    return Topology(nodes, device_types)


def load_topology(path: str | Path, *, profile: str | None = None) -> Topology:
    topology_path = Path(path)
    try:
        with topology_path.open("r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise TopologyConfigurationError(f"Invalid ITS topology {topology_path}: {exc}") from exc
    from aiops_its.its.fleet import expand_fleet
    return parse_topology(expand_fleet(document, profile))


def default_topology_path() -> Path:
    configured = getattr(settings, "ITS_TOPOLOGY_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    return Path(__file__).resolve().parents[4] / "config" / "its_topology.yaml"


@lru_cache(maxsize=4)
def _cached_topology(path: str) -> Topology:
    return load_topology(path)


def load_configured_topology() -> Topology:
    """Sync accessor: the cached inventory topology (DB backend) or the YAML file."""
    if settings.ITS_INVENTORY_BACKEND == "db":
        from aiops_its.its.inventory.store import get_topology_store

        return get_topology_store().current()
    return _cached_topology(str(default_topology_path()))


async def get_configured_topology() -> Topology:
    """Async accessor that guarantees the inventory revision was checked within the TTL."""
    if settings.ITS_INVENTORY_BACKEND == "db":
        from aiops_its.its.inventory.store import get_topology_store

        return await get_topology_store().get()
    return _cached_topology(str(default_topology_path()))
