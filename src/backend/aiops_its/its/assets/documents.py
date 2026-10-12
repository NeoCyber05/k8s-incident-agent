"""Project a parsed ``Topology`` into ``its_assets`` documents.

``_id`` is the node id. ``location`` is a GeoJSON Point in [lon, lat] order (the
2dsphere convention) and is omitted for nodes without coordinates (uplinks), so
the 2dsphere index simply skips them.
"""

from __future__ import annotations

from typing import Any

from aiops_its.its.topology import Topology


def asset_documents(topology: Topology, revision: int) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for node in topology.nodes():
        doc: dict[str, Any] = {
            "_id": node.id,
            "kind": node.kind,
            "site_id": node.site_id,
            "parents": list(node.parents),
            "display_name": node.display_name,
            "device_type": node.device_type,
            "revision": revision,
        }
        if node.geo is not None:
            doc["location"] = {"type": "Point", "coordinates": [node.geo.lon, node.geo.lat]}
        docs.append(doc)
    return docs
