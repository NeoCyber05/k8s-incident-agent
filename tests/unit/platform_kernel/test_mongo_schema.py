from __future__ import annotations

from pymongo.errors import OperationFailure, WriteError
import pytest

from k8s_incident_agent.platform_kernel.mongo_schema import (
    CollectionSpec,
    IndexSpec,
    TimeSeriesSpec,
    ensure_schema,
)


async def _options(db, name):
    reply = await db.command("listCollections", filter={"name": name})
    return reply["cursor"]["firstBatch"][0]["options"]


def _series(ttl):
    return CollectionSpec(
        name="series",
        timeseries=TimeSeriesSpec(time_field="ts", meta_field="meta"),
        expire_after_seconds=ttl,
        indexes=(IndexSpec(keys=(("meta.id", 1), ("ts", -1)), name="node_ts"),),
    )


async def test_creates_time_series_collection_with_ttl_and_index(mongo_db):
    await ensure_schema(mongo_db, (_series(3600),))
    options = await _options(mongo_db, "series")
    assert options["timeseries"]["timeField"] == "ts"
    assert options["timeseries"]["metaField"] == "meta"
    assert options["timeseries"]["granularity"] == "seconds"
    assert options["expireAfterSeconds"] == 3600
    assert "node_ts" in await mongo_db["series"].index_information()


async def test_rerun_is_idempotent_and_applies_new_ttl(mongo_db):
    await ensure_schema(mongo_db, (_series(3600),))
    await ensure_schema(mongo_db, (_series(3600),))
    await ensure_schema(mongo_db, (_series(7200),))
    assert (await _options(mongo_db, "series"))["expireAfterSeconds"] == 7200


async def test_ttl_index_on_plain_collection_is_updated_in_place(mongo_db):
    def spec(ttl):
        return CollectionSpec(
            name="dedupe",
            indexes=(IndexSpec(keys=(("processed_at", 1),), name="ttl", options={"expireAfterSeconds": ttl}),),
        )

    await ensure_schema(mongo_db, (spec(60),))
    await ensure_schema(mongo_db, (spec(120),))
    assert (await mongo_db["dedupe"].index_information())["ttl"]["expireAfterSeconds"] == 120


async def test_validator_rejects_documents_missing_required_fields(mongo_db):
    spec = CollectionSpec(
        name="validated",
        validator={"$jsonSchema": {"bsonType": "object", "required": ["state"]}},
        indexes=(IndexSpec(keys=(("state", 1),), name="state"),),
    )
    await ensure_schema(mongo_db, (spec,))
    await mongo_db["validated"].insert_one({"state": "queued"})
    with pytest.raises(WriteError):
        await mongo_db["validated"].insert_one({"other": 1})


async def test_unique_index_is_created(mongo_db):
    spec = CollectionSpec(name="uniq", indexes=(IndexSpec(keys=(("fp", 1),), name="fp", unique=True),))
    await ensure_schema(mongo_db, (spec,))
    assert (await mongo_db["uniq"].index_information())["fp"]["unique"] is True


@pytest.mark.parametrize(
    ("old_unique", "old_options", "new_unique", "new_options"),
    [
        (False, {}, True, {}),
        (False, {"sparse": True}, False, {}),
        (False, {}, False, {"sparse": True}),
        (False, {"partialFilterExpression": {"active": True}}, False, {"partialFilterExpression": {"active": False}}),
    ],
)
@pytest.mark.parametrize("conflict_code", [None, 85])
async def test_ttl_change_does_not_hide_other_index_option_drift(
    mongo_db, monkeypatch, old_unique, old_options, new_unique, new_options, conflict_code,
):
    def spec(ttl, unique, options):
        return CollectionSpec(
            name="drift",
            indexes=(IndexSpec(
                keys=(("ts", 1),), name="ttl", unique=unique,
                options={"expireAfterSeconds": ttl, **options},
            ),),
        )

    await ensure_schema(mongo_db, (spec(60, old_unique, old_options),))
    if conflict_code is not None:
        # MongoDB versions can classify combined option conflicts differently.
        # Exercise code 85 explicitly against the real persisted index metadata.
        async def conflicting_create_index(*args, **kwargs):
            raise OperationFailure("index options conflict", code=conflict_code)

        monkeypatch.setattr(type(mongo_db["drift"]), "create_index", conflicting_create_index)
    with pytest.raises(OperationFailure):
        await ensure_schema(mongo_db, (spec(120, new_unique, new_options),))
    index = (await mongo_db["drift"].index_information())["ttl"]
    assert index["expireAfterSeconds"] == 60
    assert index.get("unique", False) == old_unique
    for key, value in old_options.items():
        assert index[key] == value


async def test_ttl_change_preserves_unchanged_partial_filter(mongo_db):
    def spec(ttl):
        return CollectionSpec(name="partial", indexes=(IndexSpec(
            keys=(("ts", 1),), name="ttl",
            options={"expireAfterSeconds": ttl, "partialFilterExpression": {"active": True}},
        ),))

    await ensure_schema(mongo_db, (spec(60),))
    await ensure_schema(mongo_db, (spec(120),))
    index = (await mongo_db["partial"].index_information())["ttl"]
    assert index["expireAfterSeconds"] == 120
    assert index["partialFilterExpression"] == {"active": True}
