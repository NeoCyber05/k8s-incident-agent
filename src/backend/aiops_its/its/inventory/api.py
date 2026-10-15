"""Inventory API: read freely, write with the inventory admin token.

Every write goes through InventoryService.apply, so the topology rules in
parse_topology are the single source of validation. Inventory lives in
MongoDB; the open-incident guard still reads PostgreSQL until incidents move
(Phase 4).
"""

from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from pymongo.asynchronous.database import AsyncDatabase
import yaml

from aiops_its.its.inventory.document import (
    InventoryConflictError,
    InventoryNotFoundError,
    delete_item,
    diff_documents,
    get_item,
    list_items,
    merge_documents,
    node_ids,
    normalize,
    put_item,
)
from aiops_its.its.inventory.service import InventoryConcurrencyError, InventoryService
from aiops_its.its.topology import TopologyConfigurationError
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.mongo import get_mongo_database
from aiops_its.platform_kernel.security import verify_bearer_token

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"


def require_enabled() -> None:
    if not settings.ITS_MODULE_ENABLED:
        raise HTTPException(status_code=404, detail="ITS module is disabled")


async def require_inventory_admin(authorization: str | None = Header(None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = authorization.split("Bearer ", 1)[1].strip()
    if not verify_bearer_token(token, settings.ITS_INVENTORY_ADMIN_TOKEN or ""):
        raise HTTPException(status_code=401, detail="Invalid inventory admin token")


inventory_router = APIRouter(
    prefix="/api/v1/its/inventory", tags=["its-inventory"], dependencies=[Depends(require_enabled)]
)


# -- request bodies ----------------------------------------------------------


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GeoBody(Strict):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class MetricBody(Strict):
    key: str
    label_vi: str
    unit: str = ""
    direction: Literal["above", "below"]
    warning: float
    critical: float
    meaning: Literal["device_health", "environment"] = "device_health"
    sim: dict[str, list[float]] | None = None


class DeviceTypeBody(Strict):
    label_vi: str = Field(min_length=1, max_length=80)
    icon: str = "cpu"
    poe_watts: float = 0.0
    allowed_actions: list[str] = []
    metrics: list[MetricBody] = []
    family: Literal["ip_camera", "signal_controller", "vms", "sensor", "generic"] | None = None
    switch_loss_effect: Literal["down", "unreachable"] | None = None


class SiteBody(Strict):
    display_name: str | None = None
    route: str | None = None
    # "real": the field gateway collects this site from physical devices; the simulator skips it.
    telemetry_source: Literal["simulator", "real"] | None = None
    geo: GeoBody | None = None


class UplinkBody(Strict):
    site_id: str
    kind: str | None = None
    provider: str | None = None


class CabinetBody(Strict):
    site_id: str
    power_feed: str | None = None
    ups_capacity_min: float | None = Field(default=None, ge=0)
    mqtt_node: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    geo: GeoBody | None = None


class SwitchBody(Strict):
    cabinet_id: str
    uplink_id: str | None = None
    probe_host: str | None = Field(default=None, max_length=253)
    probe_port: int | None = Field(default=None, ge=1, le=65535)


class DeviceBody(Strict):
    type: str
    switch_id: str
    port: str | int
    model: str | None = None
    heading: str | None = None
    geo: GeoBody | None = None
    installed_at: str | None = None
    display_name: str | None = None
    attributes: dict[str, Any] = {}


BODIES: dict[str, type[Strict]] = {
    "device-types": DeviceTypeBody,
    "sites": SiteBody,
    "uplinks": UplinkBody,
    "cabinets": CabinetBody,
    "switches": SwitchBody,
    "devices": DeviceBody,
}


# -- helpers -------------------------------------------------------------------


async def active_incident_nodes(db: AsyncDatabase) -> set[str]:
    from aiops_its.its.incident_views import list_topology_incidents

    nodes: set[str] = set()
    for incident in await list_topology_incidents(db, status="ACTIVE", limit=200):
        nodes.update(str(node) for node in incident.get("root_nodes") or [])
        nodes.update(str(alert.get("node_id")) for alert in incident.get("root_alerts") or [] if alert.get("node_id"))
    return nodes


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, InventoryNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, InventoryConflictError):
        return HTTPException(status_code=409, detail={"message": str(exc), "dependents": list(exc.dependents)})
    if isinstance(exc, InventoryConcurrencyError):
        return HTTPException(status_code=409, detail={"message": "concurrent inventory write, retry", "dependents": []})
    return HTTPException(status_code=422, detail=str(exc))


_WRITE_ERRORS = (InventoryNotFoundError, InventoryConflictError, TopologyConfigurationError, InventoryConcurrencyError)


async def _apply(db: AsyncDatabase, change) -> tuple[int, dict[str, Any]]:
    try:
        return await InventoryService(db).apply(change)
    except _WRITE_ERRORS as exc:
        raise _http_error(exc) from exc


async def _guard_incidents(incidents_db: AsyncDatabase, removed: set[str]) -> None:
    busy = sorted(removed & await active_incident_nodes(incidents_db))
    if busy:
        raise HTTPException(
            status_code=409,
            detail={"message": f"node(s) {', '.join(busy)} have an open ITS incident", "dependents": busy},
        )


def _body_dict(kind: str, body: Strict) -> dict[str, Any]:
    data = body.model_dump(exclude_none=True)
    if kind == "devices":
        data["port"] = str(data["port"])
    if kind == "device-types":
        data["metrics"] = [{k: v for k, v in metric.items() if v is not None} for metric in data.get("metrics", [])]
    return data


def _item_with_builtin(kind: str, item: dict[str, Any]) -> dict[str, Any]:
    if kind == "device-types":
        from aiops_its.its.catalog import BUILTIN_TYPE_CODES

        return {**item, "builtin": item["code"] in BUILTIN_TYPE_CODES}
    return item


# -- fixed routes (declared before /{kind} routes so they win matching) ------


@inventory_router.get("/snapshot")
async def snapshot(since: int | None = Query(None), db: AsyncDatabase = Depends(get_mongo_database)):
    service = InventoryService(db)
    if since is not None and since == await service.revision():
        return Response(status_code=304)
    revision, document = await service.document()
    return {"revision": revision, "document": document}


@inventory_router.get("/export")
async def export(db: AsyncDatabase = Depends(get_mongo_database)) -> Response:
    _, document = await InventoryService(db).document()
    text = yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
    return Response(
        content=text,
        media_type="application/yaml",
        headers={"Content-Disposition": 'attachment; filename="its_inventory.yaml"'},
    )


@inventory_router.post("/import", dependencies=[Depends(require_inventory_admin)])
async def import_document(
    request: Request,
    mode: Literal["merge", "replace"] = Query("merge"),
    dry_run: bool = Query(False),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict[str, Any]:
    try:
        incoming = yaml.safe_load((await request.body()).decode("utf-8")) or {}
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=422, detail=f"invalid YAML: {exc}") from exc
    if not isinstance(incoming, dict):
        raise HTTPException(status_code=422, detail="YAML root must be a mapping")

    revision, current = await InventoryService(db).document()

    def build(base: dict[str, Any]) -> dict[str, Any]:
        return merge_documents(base, incoming) if mode == "merge" else normalize(incoming)

    try:
        preview = build(current)
        from aiops_its.its.topology import parse_topology

        parse_topology(preview)
    except TopologyConfigurationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    changes = diff_documents(current, preview)
    if dry_run:
        return {"revision": revision, "applied": False, "changes": changes}
    await _guard_incidents(db, node_ids(current) - node_ids(preview))
    revision, _ = await _apply(db, build)
    return {"revision": revision, "applied": True, "changes": changes}


# -- per-kind CRUD ---------------------------------------------------------------


def _register(kind: str, body_model: type[Strict]) -> None:
    async def list_kind(
        site: str | None = Query(None),
        type: str | None = Query(None),
        db: AsyncDatabase = Depends(get_mongo_database),
    ) -> list[dict[str, Any]]:
        _, document = await InventoryService(db).document()
        items = [_item_with_builtin(kind, item) for item in list_items(document, kind)]
        if site:
            if kind == "sites":
                items = [item for item in items if item.get("id") == site]
            else:
                items = [item for item in items if item.get("site_id") == site]
        if type and kind == "devices":
            items = [item for item in items if item.get("type") == type]
        return items

    async def get_one(item_id: str, db: AsyncDatabase = Depends(get_mongo_database)) -> dict[str, Any]:
        _, document = await InventoryService(db).document()
        try:
            return _item_with_builtin(kind, get_item(document, kind, item_id))
        except InventoryNotFoundError as exc:
            raise _http_error(exc) from exc

    async def create(
        item_id: str = Path(pattern=ID_PATTERN),
        body: body_model = ...,  # type: ignore[valid-type]
        db: AsyncDatabase = Depends(get_mongo_database),
    ) -> dict[str, Any]:
        data = _body_dict(kind, body)
        revision, document = await _apply(db, lambda doc: put_item(doc, kind, item_id, data, create=True))
        return {"revision": revision, "item": _item_with_builtin(kind, get_item(document, kind, item_id))}

    async def update(
        item_id: str,
        body: body_model = ...,  # type: ignore[valid-type]
        db: AsyncDatabase = Depends(get_mongo_database),
    ) -> dict[str, Any]:
        data = _body_dict(kind, body)
        revision, document = await _apply(db, lambda doc: put_item(doc, kind, item_id, data, create=False))
        return {"revision": revision, "item": _item_with_builtin(kind, get_item(document, kind, item_id))}

    async def delete(
        item_id: str,
        db: AsyncDatabase = Depends(get_mongo_database),
    ) -> dict[str, Any]:
        if kind != "device-types":
            await _guard_incidents(db, {item_id})
        revision, _ = await _apply(db, lambda doc: delete_item(doc, kind, item_id))
        return {"revision": revision, "deleted": item_id}

    admin = [Depends(require_inventory_admin)]
    inventory_router.add_api_route(f"/{kind}", list_kind, methods=["GET"], name=f"list_{kind}")
    inventory_router.add_api_route(f"/{kind}/{{item_id}}", get_one, methods=["GET"], name=f"get_{kind}")
    inventory_router.add_api_route(
        f"/{kind}/{{item_id}}", create, methods=["POST"], status_code=201, dependencies=admin, name=f"create_{kind}"
    )
    inventory_router.add_api_route(
        f"/{kind}/{{item_id}}", update, methods=["PUT"], dependencies=admin, name=f"update_{kind}"
    )
    inventory_router.add_api_route(
        f"/{kind}/{{item_id}}", delete, methods=["DELETE"], dependencies=admin, name=f"delete_{kind}"
    )


for _kind, _body in BODIES.items():
    _register(_kind, _body)
