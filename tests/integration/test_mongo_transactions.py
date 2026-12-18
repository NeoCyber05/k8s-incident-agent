from __future__ import annotations

import pytest
from pymongo.errors import OperationFailure

from k8s_incident_agent.platform_kernel.mongo_transactions import run_transaction


@pytest.mark.mongo
async def test_failure_after_aggregate_rolls_back_all_writes(mongo_db):
    async def write(session):
        await mongo_db.tx_probe.insert_one({"_id": "a"}, session=session)
        raise RuntimeError("injected failure")

    with pytest.raises(RuntimeError, match="injected failure"):
        await run_transaction(mongo_db, write)

    assert await mongo_db.tx_probe.count_documents({}) == 0


@pytest.mark.mongo
async def test_successful_transaction_commits_all_writes(mongo_db):
    async def write(session):
        await mongo_db.tx_probe.insert_one({"_id": "committed_1"}, session=session)
        await mongo_db.tx_probe.insert_one({"_id": "committed_2"}, session=session)
        return "success_val"

    result = await run_transaction(mongo_db, write)
    assert result == "success_val"
    assert await mongo_db.tx_probe.count_documents({"_id": {"$in": ["committed_1", "committed_2"]}}) == 2


@pytest.mark.mongo
async def test_controlled_callback_retry_semantics():
    """Verify that a fake session with transient error retries callback up to success."""
    attempts = 0

    class FakeSession:
        async def with_transaction(self, callback, **kwargs):
            nonlocal attempts
            for i in range(3):
                attempts += 1
                try:
                    return await callback(self)
                except Exception as exc:
                    if attempts < 3 and "transient" in str(exc):
                        continue
                    raise

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    class FakeClient:
        def start_session(self):
            return FakeSession()

    class FakeDB:
        def __init__(self):
            self.client = FakeClient()

    async def callback(session):
        if attempts < 3:
            raise RuntimeError("transient network issue")
        return "retried_ok"

    res = await run_transaction(FakeDB(), callback)
    assert res == "retried_ok"
    assert attempts == 3
