"""Every MongoDB collection of the application, and the deploy-time bootstrap.

Run before the API starts: ``python -m aiops_its.mongo_collections``.
"""

from __future__ import annotations

import asyncio

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.actions.schema import collection_specs as actions_collection_specs
from aiops_its.alerts.schema import collection_specs as alerts_collection_specs
from aiops_its.chat_sessions.schema import collection_specs as chat_sessions_collection_specs
from aiops_its.detection.smart.schema import collection_specs as smart_detection_collection_specs
from aiops_its.integrations.schema import collection_specs as integrations_collection_specs
from aiops_its.its.assets.schema import assets_collection_spec
from aiops_its.its.inventory.schema import inventory_collection_spec
from aiops_its.its.telemetry.schema import telemetry_collection_spec
from aiops_its.lab.schema import collection_specs as lab_collection_specs
from aiops_its.llm.schema import collection_specs as llm_collection_specs
from aiops_its.logformats.store import log_profiles_collection_spec
from aiops_its.notifications.schema import collection_specs as notifications_collection_specs
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.mongo import close_mongo_client, get_mongo_database
from aiops_its.platform_kernel.mongo_messaging_schema import collection_specs as messaging_collection_specs
from aiops_its.platform_kernel.mongo_schema import CollectionSpec, ensure_schema
from aiops_its.telegram_chat.schema import collection_specs as telegram_collection_specs
from aiops_its.rca.schema import collection_specs as rca_collection_specs


def all_collection_specs() -> tuple[CollectionSpec, ...]:
    specs: list[CollectionSpec] = [
        telemetry_collection_spec(settings.ITS_TELEMETRY_TTL_SECONDS),
        inventory_collection_spec(),
        assets_collection_spec(),
        log_profiles_collection_spec(),
    ]
    specs.extend(alerts_collection_specs())
    specs.extend(chat_sessions_collection_specs())
    specs.extend(actions_collection_specs())
    specs.extend(notifications_collection_specs())
    specs.extend(telegram_collection_specs())
    specs.extend(rca_collection_specs())
    specs.extend(integrations_collection_specs())
    specs.extend(llm_collection_specs())
    specs.extend(lab_collection_specs())
    specs.extend(smart_detection_collection_specs())
    specs.extend(messaging_collection_specs())

    # Fail fast if there are duplicate collection names
    names = [s.name for s in specs]
    if len(names) != len(set(names)):
        duplicates = [n for n in names if names.count(n) > 1]
        raise ValueError(f"Duplicate collection specs registered: {set(duplicates)}")

    return tuple(specs)


async def bootstrap(db: AsyncDatabase | None = None) -> None:
    await ensure_schema(db if db is not None else get_mongo_database(), all_collection_specs())


def main() -> None:
    async def run() -> None:
        try:
            await bootstrap()
        finally:
            await close_mongo_client()

    asyncio.run(run())


if __name__ == "__main__":
    main()
