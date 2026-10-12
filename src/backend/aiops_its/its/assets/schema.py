"""``its_assets``: per-node read model of the inventory for geospatial queries."""

from __future__ import annotations

from typing import get_args

from aiops_its.its.topology import NodeKind
from aiops_its.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

ASSETS_COLLECTION = "its_assets"
NODE_KINDS = list(get_args(NodeKind))


def assets_collection_spec() -> CollectionSpec:
    return CollectionSpec(
        name=ASSETS_COLLECTION,
        validator={
            "$jsonSchema": {
                "bsonType": "object",
                "required": ["kind", "site_id", "revision"],
                "properties": {
                    "kind": {"enum": NODE_KINDS},
                    "site_id": {"bsonType": "string"},
                    "revision": {"bsonType": ["int", "long"], "minimum": 0},
                    "location": {
                        "bsonType": "object",
                        "required": ["type", "coordinates"],
                        "properties": {
                            "type": {"enum": ["Point"]},
                            "coordinates": {
                                "bsonType": "array",
                                "minItems": 2,
                                "maxItems": 2,
                                "items": {"bsonType": ["double", "int", "long"]},
                            },
                        },
                    },
                },
            }
        },
        indexes=(
            # $geoNear / $geoWithin; kind as a trailing key filters inside the geo scan.
            IndexSpec(keys=(("location", "2dsphere"), ("kind", 1)), name="location_kind"),
            # Non-geo listings by kind and site.
            IndexSpec(keys=(("kind", 1), ("site_id", 1)), name="kind_site"),
        ),
    )
