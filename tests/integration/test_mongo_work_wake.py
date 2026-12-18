from __future__ import annotations

import asyncio
import pytest

from k8s_incident_agent.platform_kernel.mongo_wake import MongoWakeListener, QueueWatch
from k8s_incident_agent.platform_kernel.work_wake import WorkKind


@pytest.mark.asyncio
async def test_startup_signals_rescan_without_new_insert():
    class FakeDB:
        pass

    listener = MongoWakeListener(FakeDB(), (QueueWatch("rca_runs", WorkKind.RCA),))
    try:
        kinds = await listener.wait(timeout_seconds=0.1)
        assert WorkKind.RCA in kinds
    finally:
        await listener.close()


@pytest.mark.mongo
async def test_startup_and_live_wake_on_mongo(mongo_db):
    listener = MongoWakeListener(
        mongo_db,
        (
            QueueWatch("rca_runs", WorkKind.RCA),
            QueueWatch("notification_attempts", WorkKind.NOTIFICATION),
        ),
    )
    try:
        # First wait signals initial sweep of all watches
        initial = await listener.wait(timeout_seconds=1.0)
        assert WorkKind.RCA in initial
        assert WorkKind.NOTIFICATION in initial

        # Second wait times out if no insert
        empty = await listener.wait(timeout_seconds=0.05)
        assert len(empty) == 0
    finally:
        await listener.close()
