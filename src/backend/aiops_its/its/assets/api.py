"""Geospatial questions over the ITS asset projection (``its_assets``)."""

from __future__ import annotations

from typing import Any, get_args

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.its.assets.geometry import corridor_area
from aiops_its.its.assets.repository import AssetRepository
from aiops_its.its.inventory.api import ID_PATTERN, require_enabled
from aiops_its.its.topology import NodeKind
from aiops_its.platform_kernel.mongo import get_mongo_database

KIND_ORDER = {kind: index for index, kind in enumerate(get_args(NodeKind))}

geo_router = APIRouter(prefix="/api/v1/its/geo", tags=["its-geo"], dependencies=[Depends(require_enabled)])


@geo_router.get("/nearby")
async def nearby_point(
    lat: float = Query(ge=-90, le=90),
    lon: float = Query(ge=-180, le=180),
    radius_m: float = Query(300, gt=0, le=5000),
    kind: list[NodeKind] = Query(default=[]),
    device_type: list[str] = Query(default=[]),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict[str, Any]:
    assets = await AssetRepository(db).nearby(
        lon, lat, radius_m=radius_m, kinds=kind, device_types=device_type, limit=limit
    )
    return {"lat": lat, "lon": lon, "radius_m": radius_m, "assets": assets}


@geo_router.get("/nodes/{node_id}/nearby")
async def nearby_node(
    node_id: str = Path(pattern=ID_PATTERN),
    radius_m: float = Query(300, gt=0, le=5000),
    kind: list[NodeKind] = Query(default=[]),
    device_type: list[str] = Query(default=[]),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict[str, Any]:
    repository = AssetRepository(db)
    location = await repository.location_of(node_id)
    if location is None:
        raise HTTPException(status_code=404, detail=f"{node_id} is unknown or has no location")
    assets = await repository.nearby(
        *location, radius_m=radius_m, kinds=kind, device_types=device_type, exclude=(node_id,), limit=limit
    )
    return {"node_id": node_id, "radius_m": radius_m, "assets": assets}


@geo_router.get("/corridors/{corridor_id}/assets")
async def corridor_assets(
    corridor_id: str = Path(pattern=ID_PATTERN),
    buffer_m: float = Query(150, gt=0, le=2000),
    kind: list[NodeKind] = Query(default=[]),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict[str, Any]:
    from aiops_its.its.corridors import load_corridors
    from aiops_its.its.topology import get_configured_topology

    topology = await get_configured_topology()
    corridor = next((item for item in load_corridors(topology) if item["id"] == corridor_id), None)
    if corridor is None:
        raise HTTPException(status_code=404, detail=f"corridor {corridor_id} not found")
    points = [
        (node.geo.lon, node.geo.lat)
        for node in (topology.get(site) for site in corridor["sites"])
        if node is not None and node.geo is not None
    ]
    assets = await AssetRepository(db).along(corridor_area(points, buffer_m), kinds=kind)
    order = {site: index for index, site in enumerate(corridor["sites"])}
    assets.sort(key=lambda item: (order.get(item["site_id"], len(order)), KIND_ORDER[item["kind"]], item["id"]))
    return {
        "corridor_id": corridor_id,
        "name": corridor["name"],
        "sites": corridor["sites"],
        "buffer_m": buffer_m,
        "assets": assets,
    }
