import pytest

from k8s_incident_agent import mongo_collections
from k8s_incident_agent.logformats.store import (
    LOG_PROFILES_COLLECTION,
    LogProfileConflictError,
    LogProfileNotFoundError,
    LogProfileStore,
    log_profiles_collection_spec,
)
from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema
from k8s_incident_agent.rca.log_profiles import profile_from_mapping

TEMPLATES = {"error_logs": '{service="{service}", log_type="{log_type}"} | regexp `^(?P<level>[A-Z]+) (?P<message>.*)$`'}


def make_profile(log_type="spring_app", severity=None):
    return profile_from_mapping(
        {
            "log_type": log_type,
            "parser": "regexp",
            "parser_expression": r"^(?P<level>[A-Z]+) (?P<message>.*)$",
            "field_mapping": {"severity": "level", "message": "message"},
            "severity_mapping": severity or {"warn.level": "WARN", "$odd": "ERROR"},
            "query_templates": TEMPLATES,
            "multiline": {"first_line_pattern": r"^[A-Z]", "max_lines": 20},
        }
    )


@pytest.fixture
async def store(mongo_db):
    await ensure_schema(mongo_db, [log_profiles_collection_spec()])
    return LogProfileStore(mongo_db)


def test_spec_is_registered():
    names = [spec.name for spec in mongo_collections.all_collection_specs()]
    assert LOG_PROFILES_COLLECTION in names


async def test_create_and_get_round_trip(store):
    created = await store.create(make_profile(), services=["payment-service"], sample_records=["WARN x"],
                                 source={"detector_id": "manual", "llm_assisted": False})
    assert created.revision == 1
    loaded = await store.get("spring_app")
    assert loaded.profile == created.profile
    assert loaded.profile.severity_mapping == {"warn.level": "WARN", "$odd": "ERROR"}
    assert loaded.profile.multiline.max_lines == 20
    assert loaded.services == ("payment-service",)
    assert loaded.sample_records == ("WARN x",)
    assert await store.get("missing") is None


async def test_duplicate_create_conflicts(store):
    await store.create(make_profile(), services=[], sample_records=[], source={})
    with pytest.raises(LogProfileConflictError):
        await store.create(make_profile(), services=[], sample_records=[], source={})


async def test_update_uses_optimistic_revision(store):
    await store.create(make_profile(), services=[], sample_records=[], source={})
    updated = await store.update(make_profile(severity={"warn": "WARN"}), services=["a"], sample_records=[],
                                 source={}, expected_revision=1)
    assert updated.revision == 2 and updated.services == ("a",)
    with pytest.raises(LogProfileConflictError):
        await store.update(make_profile(), services=[], sample_records=[], source={}, expected_revision=1)
    with pytest.raises(LogProfileNotFoundError):
        await store.update(make_profile("ghost"), services=[], sample_records=[], source={}, expected_revision=1)


async def test_delete_and_bound_elsewhere_and_change_marker(store):
    empty_marker = await store.change_marker()
    await store.create(make_profile("one"), services=["svc-a", "svc-b"], sample_records=[], source={})
    await store.create(make_profile("two"), services=[], sample_records=[], source={})
    assert await store.change_marker() != empty_marker
    assert await store.bound_elsewhere(["svc-a", "svc-c"], exclude_log_type="two") == {"svc-a": "one"}
    assert await store.bound_elsewhere(["svc-a"], exclude_log_type="one") == {}
    await store.delete("one")
    assert [item.profile.log_type for item in await store.list()] == ["two"]
    with pytest.raises(LogProfileNotFoundError):
        await store.delete("one")
