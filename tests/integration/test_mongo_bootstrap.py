"""Integration tests for mongo_bootstrap.py idempotency and readiness verification."""

from __future__ import annotations

import pytest

from aiops_its.its.inventory.schema import INVENTORY_COLLECTION, INVENTORY_DOC_ID
from aiops_its.llm.models import LLM_SETTINGS_ROW_ID
from aiops_its.mongo_bootstrap import (
    bootstrap_operational_data,
    check_mongo_readiness,
)


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_bootstrap_preserves_inventory_and_llm_configuration(mongo_db):
    """Confirm bootstrap is strictly idempotent and does not overwrite inventory."""
    await bootstrap_operational_data(mongo_db, seed_demo=True)
    before = await mongo_db.its_inventory.find_one({})
    assert before is not None

    # Run bootstrap a second time
    await bootstrap_operational_data(mongo_db, seed_demo=True)
    after = await mongo_db.its_inventory.find_one({})
    assert before == after


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_bootstrap_preserves_customized_llm_settings(mongo_db):
    """Existing user configuration/bindings must never be reset to default templates."""
    await bootstrap_operational_data(mongo_db, seed_demo=True)

    # Customize an LLM setting
    await mongo_db.llm_settings.update_one(
        {"_id": LLM_SETTINGS_ROW_ID},
        {"$set": {"model": "custom/production-llm", "api_key_hint": "...custom"}},
    )
    # Enable an LLM binding
    await mongo_db.llm_bindings.update_one(
        {"_id": "rca"},
        {"$set": {"connection_id": "conn-custom", "enabled": True}},
    )

    # Run bootstrap again
    await bootstrap_operational_data(mongo_db, seed_demo=True)

    settings_doc = await mongo_db.llm_settings.find_one({"_id": LLM_SETTINGS_ROW_ID})
    assert settings_doc["model"] == "custom/production-llm"
    assert settings_doc["api_key_hint"] == "...custom"

    rca_binding = await mongo_db.llm_bindings.find_one({"_id": "rca"})
    assert rca_binding["connection_id"] == "conn-custom"
    assert rca_binding["enabled"] is True


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_check_mongo_readiness_on_valid_cluster(mongo_db):
    """check_mongo_readiness returns valid dictionary when connected to a replica set."""
    status = await check_mongo_readiness(mongo_db)
    assert status["ping"] == "ok"
    assert "replica_set" in status
    assert status["status"] == "ready"
