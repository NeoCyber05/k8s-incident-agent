"""Idempotent operational data and schema bootstrap for MongoDB.

Initializes required MongoDB collections, indexes, and initial operational seeds
(inventory, default LLM settings/bindings) without destroying existing data.
Supports readiness and capability checks for replica sets, transactions, and change streams.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import sys
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from aiops_its.its.inventory.bootstrap import bootstrap_inventory
from aiops_its.its.inventory.schema import INVENTORY_COLLECTION, INVENTORY_DOC_ID
from aiops_its.its.inventory.service import seed_document, utc_now
from aiops_its.llm.documents import llm_binding_to_document
from aiops_its.llm.repository import PURPOSES
from aiops_its.llm.models import LLM_SETTINGS_ROW_ID
from aiops_its.mongo_collections import all_collection_specs
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.mongo import close_mongo_client, get_mongo_database
from aiops_its.platform_kernel.mongo_schema import ensure_schema
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.mongo_bootstrap")


async def check_mongo_readiness(db: AsyncDatabase) -> dict[str, Any]:
    """Verify MongoDB connectivity, replica set capability, and basic operational readiness.

    Raises RuntimeError if MongoDB is unreachable or running in standalone mode (no replica set).
    """
    try:
        ping_res = await db.command("ping")
        if not ping_res.get("ok"):
            raise RuntimeError(f"MongoDB ping failed: {ping_res}")

        hello = await db.command("hello")
        replica_set = hello.get("setName")
        if not replica_set:
            raise RuntimeError(
                "MongoDB is running in standalone mode (no replica set). "
                "A replica set is required for transactions and change streams."
            )

        return {
            "ping": "ok",
            "replica_set": replica_set,
            "is_writable_primary": hello.get("isWritablePrimary", False),
            "status": "ready",
        }
    except PyMongoError as exc:
        raise RuntimeError(f"MongoDB readiness check failed: {exc}") from exc


async def bootstrap_operational_data(db: AsyncDatabase, *, seed_demo: bool = False) -> None:
    """Ensure operational collections, indexes, and idempotent demo defaults in MongoDB.

    Safe to run repeatedly; existing inventory, configuration, and credentials will not be overwritten.
    """
    logger.info("Ensuring core MongoDB collections and indexes...")
    await ensure_schema(db, all_collection_specs())

    # 1. Bootstrap ITS inventory (idempotent seed & asset projection)
    if seed_demo:
        inv_doc = await db[INVENTORY_COLLECTION].find_one({"_id": INVENTORY_DOC_ID})
        if inv_doc is None:
            logger.info("Seeding initial ITS inventory document...")
            seed = seed_document()
            now = utc_now()
            await db[INVENTORY_COLLECTION].update_one(
                {"_id": INVENTORY_DOC_ID},
                {"$setOnInsert": {"revision": 1, "document": seed, "updated_at": now}},
                upsert=True,
            )
    logger.info("Synchronizing ITS assets projection...")
    await bootstrap_inventory(db, backend=settings.ITS_INVENTORY_BACKEND)

    # 2. Seed initial LLM settings & bindings using $setOnInsert (never overwrites existing config)
    logger.info("Ensuring LLM default settings and bindings...")
    now_utc = datetime.now(timezone.utc)
    await db.llm_settings.update_one(
        {"_id": LLM_SETTINGS_ROW_ID},
        {
            "$setOnInsert": {
                "_id": LLM_SETTINGS_ROW_ID,
                "revision": 1,
                "provider": "gemini",
                "model": settings.LLM_MODEL,
                "base_url": settings.LLM_BASE_URL,
                "timeout_seconds": settings.LLM_TIMEOUT_SECONDS,
                "encrypted_api_key": None,
                "api_key_hint": None,
                "updated_at": now_utc,
            }
        },
        upsert=True,
    )

    for purpose in PURPOSES:
        await db.llm_bindings.update_one(
            {"_id": purpose},
            {
                "$setOnInsert": llm_binding_to_document(
                    purpose=purpose, connection_id=None, model=None, revision=0, updated_at=now_utc
                )
            },
            upsert=True,
        )

    logger.info("MongoDB operational data bootstrap completed successfully.")


async def _run_cli(seed_demo: bool, check: bool) -> int:
    db = get_mongo_database()
    try:
        if check:
            logger.info("Checking MongoDB readiness...")
            status = await check_mongo_readiness(db)
            print(f"[CHECK PASS] MongoDB ready: {status}")

        await bootstrap_operational_data(db, seed_demo=seed_demo)
        print("[BOOTSTRAP PASS] MongoDB bootstrap completed.")
        return 0
    except Exception as exc:
        logger.error(f"MongoDB bootstrap/check failed: {exc}")
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    finally:
        await close_mongo_client()


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap operational data and indexes in MongoDB")
    parser.add_argument("--seed-demo", action="store_true", help="Seed default inventory and LLM templates if empty")
    parser.add_argument("--check", action="store_true", help="Check MongoDB connectivity and replica set capability")

    args = parser.parse_args()
    exit_code = asyncio.run(_run_cli(seed_demo=args.seed_demo, check=args.check))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
