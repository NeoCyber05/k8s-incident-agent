"""Pure edits over the ITS inventory document.

The document has the exact shape of ``config/its_topology.yaml`` (plus a
``device_types:`` block). Every edit returns a new document and validates it
with ``parse_topology``, so the API, YAML import and seeding share one set of
rules. No I/O here.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Literal

from aiops_its.its.catalog import BUILTIN_TYPE_CODES, DEFAULT_DEVICE_TYPES
from aiops_its.its.topology import parse_topology

Kind = Literal["device-types", "sites", "uplinks", "cabinets", "switches", "devices"]
KINDS: tuple[str, ...] = ("device-types", "sites", "uplinks", "cabinets", "switches", "devices")

# Device fields stored at the top level of devices.<id>; everything else is a type-specific attribute.
DEVICE_FIELDS = ("type", "model", "heading", "geo", "installed_at", "display_name")
BUILTIN_EDITABLE = ("label_vi", "icon")
# Optional switch fields kept beside uplink/ports (real collectors probe the switch at probe_host:probe_port).
SWITCH_FIELDS = ("probe_host", "probe_port")


class InventoryNotFoundError(LookupError):
    pass


class InventoryConflictError(ValueError):
    def __init__(self, message: str, *, dependents: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.dependents = dependents


def normalize(document: Any) -> dict[str, Any]:
    """JSON-safe deep copy with string port keys and an explicit device catalog."""
    doc = json.loads(json.dumps(document or {}, default=str))
    doc.setdefault("device_types", copy.deepcopy(DEFAULT_DEVICE_TYPES))
    doc.setdefault("sites", {})
    doc.setdefault("devices", {})
    return doc


# -- navigation ------------------------------------------------------------


def _site(doc: dict[str, Any], site_id: str) -> dict[str, Any]:
    site = doc["sites"].get(site_id)
    if site is None:
        raise InventoryNotFoundError(f"site {site_id} not found")
    return site


def _cabinets(doc: dict[str, Any]):
    for site_id, site in doc["sites"].items():
        for cabinet_id, cabinet in (site.get("cabinets") or {}).items():
            yield site_id, cabinet_id, cabinet


def _switches(doc: dict[str, Any]):
    for site_id, cabinet_id, cabinet in _cabinets(doc):
        for switch_id, switch in (cabinet.get("switches") or {}).items():
            yield site_id, cabinet_id, switch_id, switch


def _cabinet(doc: dict[str, Any], cabinet_id: str) -> dict[str, Any]:
    for _, found_id, cabinet in _cabinets(doc):
        if found_id == cabinet_id:
            return cabinet
    raise InventoryNotFoundError(f"cabinet {cabinet_id} not found")


def _switch(doc: dict[str, Any], switch_id: str) -> dict[str, Any]:
    for _, _, found_id, switch in _switches(doc):
        if found_id == switch_id:
            return switch
    raise InventoryNotFoundError(f"switch {switch_id} not found")


def _attachments(doc: dict[str, Any]) -> dict[str, tuple[str, str, str]]:
    """device_id -> (site_id, switch_id, port)."""
    return {
        str(device_id): (site_id, switch_id, str(port))
        for site_id, _, switch_id, switch in _switches(doc)
        for port, device_id in (switch.get("ports") or {}).items()
    }


def _pop_child(doc: dict[str, Any], bucket: str, item_id: str) -> dict[str, Any]:
    """Remove sites.*.<bucket>.<item_id> (uplinks/cabinets) and return it."""
    for site in doc["sites"].values():
        children = site.get(bucket) or {}
        if item_id in children:
            return children.pop(item_id) or {}
    return {}


def _pop_switch(doc: dict[str, Any], switch_id: str) -> dict[str, Any]:
    for _, _, cabinet in _cabinets(doc):
        switches = cabinet.get("switches") or {}
        if switch_id in switches:
            return switches.pop(switch_id) or {}
    return {}


def _detach(doc: dict[str, Any], device_id: str) -> None:
    for _, _, _, switch in _switches(doc):
        ports = switch.get("ports") or {}
        for port in [port for port, attached in ports.items() if attached == device_id]:
            del ports[port]


# -- read ------------------------------------------------------------------


def _item_id(kind: str, record: dict[str, Any]) -> str:
    return record["code"] if kind == "device-types" else record["id"]


def list_items(document: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    doc = document
    if kind == "device-types":
        return [{"code": code, **spec} for code, spec in sorted(doc["device_types"].items())]
    if kind == "sites":
        return [
            {"id": site_id, **{k: v for k, v in site.items() if k not in ("uplinks", "cabinets")}}
            for site_id, site in sorted(doc["sites"].items())
        ]
    if kind == "uplinks":
        return sorted(
            (
                {"id": uplink_id, "site_id": site_id, **(uplink or {})}
                for site_id, site in doc["sites"].items()
                for uplink_id, uplink in (site.get("uplinks") or {}).items()
            ),
            key=lambda item: item["id"],
        )
    if kind == "cabinets":
        return sorted(
            (
                {"id": cabinet_id, "site_id": site_id, **{k: v for k, v in cabinet.items() if k != "switches"}}
                for site_id, cabinet_id, cabinet in _cabinets(doc)
            ),
            key=lambda item: item["id"],
        )
    if kind == "switches":
        return sorted(
            (
                {
                    "id": switch_id,
                    "site_id": site_id,
                    "cabinet_id": cabinet_id,
                    "uplink_id": switch.get("uplink"),
                    **{key: switch[key] for key in SWITCH_FIELDS if key in switch},
                }
                for site_id, cabinet_id, switch_id, switch in _switches(doc)
            ),
            key=lambda item: item["id"],
        )
    if kind == "devices":
        attachments = _attachments(doc)
        items = []
        for device_id, device in sorted(doc["devices"].items()):
            site_id, switch_id, port = attachments.get(device_id, (None, None, None))
            record = {"id": device_id, "site_id": site_id, "switch_id": switch_id, "port": port}
            record.update({key: device[key] for key in DEVICE_FIELDS if key in device})
            record["attributes"] = {k: v for k, v in device.items() if k not in DEVICE_FIELDS}
            items.append(record)
        return items
    raise ValueError(f"unknown inventory kind {kind!r}")


def get_item(document: dict[str, Any], kind: str, item_id: str) -> dict[str, Any]:
    for record in list_items(document, kind):
        if _item_id(kind, record) == item_id:
            return record
    raise InventoryNotFoundError(f"{kind} {item_id} not found")


def _exists(document: dict[str, Any], kind: str, item_id: str) -> bool:
    return any(_item_id(kind, record) == item_id for record in list_items(document, kind))


# -- write -----------------------------------------------------------------


def put_item(
    document: dict[str, Any], kind: str, item_id: str, body: dict[str, Any], *, create: bool
) -> dict[str, Any]:
    """Create (``create=True``) or replace one item; returns a new validated document."""
    doc = copy.deepcopy(document)
    exists = _exists(doc, kind, item_id)
    if create and exists:
        raise InventoryConflictError(f"{kind} {item_id} already exists")
    if not create and not exists:
        raise InventoryNotFoundError(f"{kind} {item_id} not found")
    body = {key: value for key, value in copy.deepcopy(body).items() if value is not None}

    if kind == "device-types":
        if item_id in BUILTIN_TYPE_CODES and exists:
            current = doc["device_types"][item_id]
            body = {**current, **{key: body[key] for key in BUILTIN_EDITABLE if key in body}}
        doc["device_types"][item_id] = body
    elif kind == "sites":
        site = doc["sites"].get(item_id, {})
        children = {key: site[key] for key in ("uplinks", "cabinets") if key in site}
        doc["sites"][item_id] = {**body, **children}
    elif kind == "uplinks":
        site_id = body.pop("site_id")
        _pop_child(doc, "uplinks", item_id)
        _site(doc, site_id).setdefault("uplinks", {})[item_id] = body
    elif kind == "cabinets":
        site_id = body.pop("site_id")
        switches = _pop_child(doc, "cabinets", item_id).get("switches", {})
        _site(doc, site_id).setdefault("cabinets", {})[item_id] = {**body, "switches": switches}
    elif kind == "switches":
        cabinet = _cabinet(doc, body["cabinet_id"])  # raises InventoryNotFoundError
        ports = _pop_switch(doc, item_id).get("ports", {})
        switch: dict[str, Any] = {"ports": ports}
        if body.get("uplink_id"):
            switch = {"uplink": body["uplink_id"], **switch}
        switch.update({key: body[key] for key in SWITCH_FIELDS if key in body})
        cabinet.setdefault("switches", {})[item_id] = switch
    elif kind == "devices":
        switch_id = body.pop("switch_id")
        port = str(body.pop("port"))
        attributes = body.pop("attributes", None) or {}
        _detach(doc, item_id)
        ports = _switch(doc, switch_id).setdefault("ports", {})
        if port in ports:
            raise InventoryConflictError(
                f"port {port} on {switch_id} is used by {ports[port]}", dependents=(ports[port],)
            )
        ports[port] = item_id
        doc["devices"][item_id] = {**attributes, **{key: body[key] for key in DEVICE_FIELDS if key in body}}
    else:
        raise ValueError(f"unknown inventory kind {kind!r}")

    parse_topology(doc)
    return doc


def delete_item(document: dict[str, Any], kind: str, item_id: str) -> dict[str, Any]:
    doc = copy.deepcopy(document)
    get_item(doc, kind, item_id)  # raises InventoryNotFoundError

    def blocked(dependents) -> None:
        dependents = tuple(sorted(dependents))
        if dependents:
            raise InventoryConflictError(
                f"{kind} {item_id} still has dependents: {', '.join(dependents)}", dependents=dependents
            )

    if kind == "device-types":
        if item_id in BUILTIN_TYPE_CODES:
            raise InventoryConflictError(f"built-in device type {item_id} cannot be deleted")
        blocked(device_id for device_id, device in doc["devices"].items() if device.get("type") == item_id)
        del doc["device_types"][item_id]
    elif kind == "sites":
        site = doc["sites"][item_id]
        blocked([*(site.get("cabinets") or {}), *(site.get("uplinks") or {})])
        del doc["sites"][item_id]
    elif kind == "uplinks":
        blocked(switch_id for _, _, switch_id, switch in _switches(doc) if switch.get("uplink") == item_id)
        _pop_child(doc, "uplinks", item_id)
    elif kind == "cabinets":
        blocked(_cabinet(doc, item_id).get("switches") or {})
        _pop_child(doc, "cabinets", item_id)
    elif kind == "switches":
        blocked((_switch(doc, item_id).get("ports") or {}).values())
        _pop_switch(doc, item_id)
    elif kind == "devices":
        _detach(doc, item_id)
        del doc["devices"][item_id]

    parse_topology(doc)
    return doc


def merge_documents(base: dict[str, Any], incoming: Any) -> dict[str, Any]:
    """Upsert ``incoming`` into ``base`` at every mapping level; lists are replaced."""

    def merge(target: dict[str, Any], source: dict[str, Any]) -> None:
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                merge(target[key], value)
            else:
                target[key] = copy.deepcopy(value)

    doc = copy.deepcopy(base)
    merge(doc, json.loads(json.dumps(incoming or {}, default=str)))
    return normalize(doc)


def node_ids(document: dict[str, Any]) -> set[str]:
    """Every topology node id (sites, uplinks, cabinets, switches, devices)."""
    return {
        _item_id(kind, record)
        for kind in KINDS
        if kind != "device-types"
        for record in list_items(document, kind)
    }


def diff_documents(old: dict[str, Any], new: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
    changes: dict[str, dict[str, list[str]]] = {}
    for kind in KINDS:
        before = {_item_id(kind, record): record for record in list_items(old, kind)}
        after = {_item_id(kind, record): record for record in list_items(new, kind)}
        changes[kind] = {
            "created": sorted(set(after) - set(before)),
            "updated": sorted(key for key in set(after) & set(before) if after[key] != before[key]),
            "deleted": sorted(set(before) - set(after)),
        }
    return changes
