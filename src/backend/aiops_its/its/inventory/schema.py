"""``its_inventory``: the whole editable topology as one versioned document.

One document on purpose: parse_topology validates cross-references (ports,
uplinks, device types) over the whole tree, and a single-document write is atomic.
"""

from __future__ import annotations

from aiops_its.platform_kernel.mongo_schema import CollectionSpec

INVENTORY_COLLECTION = "its_inventory"
INVENTORY_DOC_ID = "current"


def inventory_collection_spec() -> CollectionSpec:
    return CollectionSpec(
        name=INVENTORY_COLLECTION,
        validator={
            "$jsonSchema": {
                "bsonType": "object",
                "required": ["revision", "document", "updated_at"],
                "properties": {
                    "revision": {"bsonType": ["int", "long"], "minimum": 1},
                    "document": {"bsonType": "object"},
                    "updated_at": {"bsonType": "date"},
                },
            }
        },
    )
