"""Shared fixtures using a real MongoDB (Atlas Local).

Each test gets a throwaway database. Without a reachable server Mongo tests
skip, unless REQUIRE_MONGO=1. Mocks cannot exercise time series collections,
window functions, change streams, or transactions.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from typing import Any
import uuid

from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError
import pytest

DEFAULT_TEST_URI = (
    "mongodb://k8s_incident_agent:k8s_incident_agent_secret@localhost:27017/"
    "?directConnection=true&authSource=admin"
)
MONGO_FIXTURES = {"mongo_client", "mongo_db", "mongo_session_factory", "sync_mongo_db"}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if MONGO_FIXTURES.intersection(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.mongo)


@pytest.fixture(autouse=True)
def _isolate_process_mongo(monkeypatch):
    """Keep code under test away from the developer's real database.

    Services and ``create_app`` fall back to the process-wide client
    (``get_mongo_database()``), which points at ``settings.MONGODB_DATABASE``.
    Every test gets its own throwaway name instead, and the client is reset so
    it is never shared across event loops.
    """
    from k8s_incident_agent.platform_kernel import mongo as mongo_module
    from k8s_incident_agent.platform_kernel.config import settings

    uri = os.getenv("MONGODB_TEST_URI", DEFAULT_TEST_URI)
    name = f"aiops_test_proc_{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(settings, "MONGODB_URI", uri)
    monkeypatch.setattr(settings, "MONGODB_DATABASE", name)
    monkeypatch.setattr(mongo_module, "_client", None)
    yield
    if mongo_module._client is not None:
        # Something used the process-wide client: drop whatever it created.
        from pymongo import MongoClient

        try:
            with MongoClient(uri, serverSelectionTimeoutMS=1500) as sync_client:
                sync_client.drop_database(name)
        except PyMongoError:
            pass
    mongo_module._client = None


@pytest.fixture
async def mongo_client():
    uri = os.getenv("MONGODB_TEST_URI", DEFAULT_TEST_URI)
    client: AsyncMongoClient = AsyncMongoClient(
        uri, tz_aware=True, uuidRepresentation="standard", serverSelectionTimeoutMS=1500
    )
    try:
        try:
            await client.admin.command("ping")
            hello = await client.admin.command("hello")
            if not hello.get("setName"):
                if os.getenv("REQUIRE_MONGO") == "1":
                    pytest.fail("MongoDB replica set required (REQUIRE_MONGO=1) but server is standalone (no setName)")
                pytest.skip("MongoDB is standalone; replica set required for transactions and change streams")
        except PyMongoError:
            if os.getenv("REQUIRE_MONGO") == "1":
                pytest.fail("MongoDB required (REQUIRE_MONGO=1) but unreachable")
            pytest.skip("MongoDB not reachable; run `make mongo-up` or set MONGODB_TEST_URI")
        yield client
    finally:
        await client.close()


@pytest.fixture
async def mongo_db(mongo_client, monkeypatch):
    from k8s_incident_agent.platform_kernel.config import settings

    name = f"aiops_test_{uuid.uuid4().hex[:12]}"
    # Code that falls back to the process-wide client sees this same throwaway database.
    monkeypatch.setattr(settings, "MONGODB_DATABASE", name)
    try:
        yield mongo_client[name]
    finally:
        await mongo_client.drop_database(name)


def _winning_plans(node: Any):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "winningPlan":
                yield value
            else:
                yield from _winning_plans(value)
    elif isinstance(node, list):
        for item in node:
            yield from _winning_plans(item)


@pytest.fixture
def assert_uses_index():
    """Assert that a find or aggregation winning plan uses IXSCAN, never COLLSCAN."""

    async def check(
        collection,
        *,
        filter: dict | None = None,
        sort: list | None = None,
        pipeline: list | None = None,
    ):
        if pipeline is not None:
            plan = await collection.database.command(
                "explain",
                {"aggregate": collection.name, "pipeline": pipeline, "cursor": {}},
                verbosity="queryPlanner",
            )
        else:
            cursor = collection.find(filter or {})
            if sort:
                cursor = cursor.sort(sort)
            plan = await cursor.explain()
        winning = json.dumps(list(_winning_plans(plan)), default=str)
        assert winning != "[]", (
            f"no winningPlan in explain output: {json.dumps(plan, default=str)[:2000]}"
        )
        assert "IXSCAN" in winning, f"expected an index scan, winning plan: {winning[:2000]}"
        assert "COLLSCAN" not in winning, f"collection scan in winning plan: {winning[:2000]}"

    return check


@pytest.fixture
def mongo_session_factory(mongo_db):
    """Session-factory shaped access to the throwaway database for services that still take one."""

    @asynccontextmanager
    async def factory():
        yield mongo_db

    return factory


@pytest.fixture
def sync_mongo_db(_isolate_process_mongo):
    """Synchronous handle on this test's process-wide database, for ``TestClient`` tests.

    ``TestClient`` runs the app on its own event loop, where the app lazily creates
    the process-wide async client; assertions read the same database synchronously.
    """
    from pymongo import MongoClient

    from k8s_incident_agent.platform_kernel.config import settings

    client: MongoClient = MongoClient(
        settings.MONGODB_URI, tz_aware=True, uuidRepresentation="standard", serverSelectionTimeoutMS=1500
    )
    try:
        try:
            client.admin.command("ping")
        except PyMongoError:
            if os.getenv("REQUIRE_MONGO") == "1":
                pytest.fail("MongoDB required (REQUIRE_MONGO=1) but unreachable")
            pytest.skip("MongoDB not reachable; run `make mongo-up` or set MONGODB_TEST_URI")
        yield client[settings.MONGODB_DATABASE]
        client.drop_database(settings.MONGODB_DATABASE)
    finally:
        client.close()
