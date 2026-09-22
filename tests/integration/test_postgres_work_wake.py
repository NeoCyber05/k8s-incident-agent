import asyncio

import pytest

from aiops_its.platform_kernel.work_wake import (
    PostgresWakeListener,
    WorkKind,
    publish_work_wakeup,
)


@pytest.mark.asyncio
async def test_pg_notify_delivers_only_after_commit(postgres_work_wake_env):
    session_factory = postgres_work_wake_env["session_factory"]
    channel = postgres_work_wake_env["channel"]
    listener = PostgresWakeListener(
        dsn=postgres_work_wake_env["asyncpg_dsn"],
        channel=channel,
    )

    try:
        wait_before = asyncio.create_task(listener.wait(timeout_seconds=0.3))

        async with session_factory() as session:
            await publish_work_wakeup(session, WorkKind.RCA, channel=channel)
            # Still inside the open transaction: NOTIFY must not arrive yet.
            before_commit = await wait_before
            assert before_commit == set()

            wait_after = asyncio.create_task(listener.wait(timeout_seconds=2.0))
            await asyncio.sleep(0.05)
            await session.commit()

            after_commit = await wait_after
            assert after_commit == {WorkKind.RCA}
    finally:
        await listener.close()
