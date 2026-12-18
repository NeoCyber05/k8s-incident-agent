from __future__ import annotations

from k8s_incident_agent.platform_kernel import mongo
from k8s_incident_agent.platform_kernel.config import settings


async def test_database_uses_configured_name_and_shared_client(monkeypatch):
    monkeypatch.setattr(settings, "MONGODB_DATABASE", "aiops_unit_name")
    await mongo.close_mongo_client()
    try:
        db = mongo.get_mongo_database()
        assert db.name == "aiops_unit_name"
        assert mongo.get_mongo_client() is db.client
        assert mongo.get_mongo_client() is mongo.get_mongo_client()
    finally:
        await mongo.close_mongo_client()


async def test_close_resets_the_shared_client():
    first = mongo.get_mongo_client()
    await mongo.close_mongo_client()
    second = mongo.get_mongo_client()
    try:
        assert first is not second
    finally:
        await mongo.close_mongo_client()


async def test_client_is_timezone_aware():
    client = mongo.create_client("mongodb://localhost:27017/?directConnection=true")
    try:
        assert client.codec_options.tz_aware is True
    finally:
        await client.close()
