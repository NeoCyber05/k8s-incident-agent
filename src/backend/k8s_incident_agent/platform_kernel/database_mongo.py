"""MongoDB database module re-exporting mongo kernel functions."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo import (
    close_mongo_client,
    create_client,
    get_mongo_client,
    get_mongo_database,
)

get_db = get_mongo_database

__all__ = [
    "close_mongo_client",
    "create_client",
    "get_mongo_client",
    "get_mongo_database",
    "get_db",
]
