import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pymongo.errors import PyMongoError

from k8s_incident_agent.logformats.registry import RegistryHolder
from k8s_incident_agent.logformats.store import (
    LOG_PROFILES_COLLECTION,
    LogProfileStore,
    StoredProfile,
    log_profiles_collection_spec,
)
from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema
from k8s_incident_agent.rca.log_profiles import LogProfileConfigurationError, default_log_profiles_path, profile_from_mapping

TEMPLATES = {"error_logs": '{service="{service}", log_type="{log_type}"} | json'}


def json_profile(log_type="custom_json"):
    return profile_from_mapping(
        {"log_type": log_type, "parser": "json", "field_mapping": {"message": "msg"}, "query_templates": TEMPLATES}
    )


def stored(profile, services=()):
    now = datetime.now(timezone.utc)
    return StoredProfile(profile, tuple(services), (), {}, 1, now, now)


async def wait_for(predicate, timeout=10.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.05)


def test_current_is_builtin_until_mongo_is_loaded():
    holder = RegistryHolder()
    assert holder.current() is holder.builtin
    assert holder.current().get("application_json") is not None


def test_builtin_follows_path_and_invalid_yaml_raises(tmp_path: Path):
    path = [default_log_profiles_path()]
    holder = RegistryHolder(path_resolver=lambda: path[0])
    first = holder.current()
    broken = tmp_path / "broken.yaml"
    broken.write_text("profiles: []\n", encoding="utf-8")
    path[0] = broken
    with pytest.raises(LogProfileConfigurationError):
        holder.current()
    path[0] = default_log_profiles_path()
    assert holder.current().get("application_json") is not None
    assert first is not None


def test_merge_failure_falls_back_to_builtin():
    holder = RegistryHolder()
    holder._stored = (stored(json_profile("application_json")),)
    assert holder.current() is holder.builtin


def test_bindings_from_stored_profiles_reach_service_defaults():
    holder = RegistryHolder()
    holder._stored = (stored(json_profile(), ["payment-service"]),)
    assert holder.current().default_for_service("payment-service") == "custom_json"


@pytest.fixture
async def db(mongo_db):
    await ensure_schema(mongo_db, [log_profiles_collection_spec()])
    return mongo_db


async def test_reload_reads_mongo_and_keeps_previous_on_broken_document(db):
    holder = RegistryHolder()
    await LogProfileStore(db).create(json_profile(), services=["svc"], sample_records=[], source={})
    registry = await holder.reload(db)
    assert registry.get("custom_json") is not None and holder.current() is registry
    await db[LOG_PROFILES_COLLECTION].insert_one(
        {"_id": "broken", "log_type": "broken", "parser": "regexp", "parser_expression": "(?=x)",
         "field_mapping": {}, "query_templates": TEMPLATES, "services": [], "revision": 1,
         "updated_at": datetime.now(timezone.utc)}
    )
    assert await holder.reload(db) is registry


async def test_change_stream_reloads_other_process_writes(db):
    holder = RegistryHolder()
    holder.start(db)
    try:
        await asyncio.sleep(0.5)
        await LogProfileStore(db).create(json_profile(), services=[], sample_records=[], source={})
        await wait_for(lambda: holder.current().get("custom_json") is not None)
    finally:
        await holder.stop()


async def test_polling_takes_over_when_change_stream_fails(db, monkeypatch):
    holder = RegistryHolder(poll_interval=0.05, stream_retry_interval=60)

    async def broken_watch(_db):
        raise PyMongoError("change streams unavailable")

    monkeypatch.setattr(holder, "_watch", broken_watch)
    holder.start(db)
    try:
        await asyncio.sleep(0.2)
        await LogProfileStore(db).create(json_profile(), services=[], sample_records=[], source={})
        await wait_for(lambda: holder.current().get("custom_json") is not None)
    finally:
        await holder.stop()
