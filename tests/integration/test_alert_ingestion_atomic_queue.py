"""Atomic alert ingestion: Alert + RcaRun + NotificationAttempt + wake."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.alerts.service import AlertService
from aiops_its.notifications.domain import NotificationPhase, NotificationState
from aiops_its.notifications.persistence import NotificationAttemptModel
from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.work_wake import WorkKind
from aiops_its.rca.domain import RcaState
from aiops_its.rca.persistence import RcaRunModel


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def firing_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _with_status(payload: dict, status: str) -> dict:
    cloned = copy.deepcopy(payload)
    cloned["status"] = status
    cloned["alerts"] = [dict(cloned["alerts"][0], status=status)]
    return cloned


def _with_severity(payload: dict, severity: str) -> dict:
    cloned = copy.deepcopy(payload)
    alert = dict(cloned["alerts"][0])
    labels = dict(alert["labels"])
    labels["severity"] = severity
    alert["labels"] = labels
    cloned["alerts"] = [alert]
    cloned["commonLabels"] = {**cloned.get("commonLabels", {}), "severity": severity}
    return cloned


@pytest.mark.asyncio
async def test_new_firing_enqueues_alert_rca_and_initial(session_factory, firing_payload):
    wake = AsyncMock()
    with patch("aiops_its.alerts.service.publish_work_wakeup", wake):
        async with session_factory() as session:
            response = await AlertService(session).ingest_alertmanager_payload(firing_payload)
            assert response.accepted == 1

    async with session_factory() as session:
        alerts = (await session.execute(select(AlertRecordModel))).scalars().all()
        runs = (await session.execute(select(RcaRunModel))).scalars().all()
        attempts = (await session.execute(select(NotificationAttemptModel))).scalars().all()
        assert len(alerts) == 1
        assert len(runs) == 1
        assert len(attempts) == 1
        assert runs[0].state == RcaState.QUEUED.value
        assert attempts[0].phase == NotificationPhase.INITIAL.value
        assert attempts[0].state == NotificationState.PENDING.value
        assert attempts[0].run_id == runs[0].id
        assert attempts[0].alert_id == alerts[0].id
        assert alerts[0].content_hash
        assert alerts[0].last_seen_at is not None

    wake.assert_awaited()
    kinds = set()
    for call in wake.await_args_list:
        kinds.update(arg for arg in call.args[1:] if isinstance(arg, WorkKind))
    assert kinds == {WorkKind.RCA, WorkKind.NOTIFICATION}


@pytest.mark.asyncio
async def test_same_firing_same_hash_updates_last_seen_only(session_factory, firing_payload):
    async with session_factory() as session:
        await AlertService(session).ingest_alertmanager_payload(firing_payload)

    async with session_factory() as session:
        first = (await session.execute(select(AlertRecordModel))).scalar_one()
        first_hash = first.content_hash
        first_seen = first.last_seen_at
        first_version = first.version

    wake = AsyncMock()
    with patch("aiops_its.alerts.service.publish_work_wakeup", wake):
        async with session_factory() as session:
            response = await AlertService(session).ingest_alertmanager_payload(firing_payload)
            assert response.duplicate == 1
            assert response.accepted == 0

    async with session_factory() as session:
        alert = (await session.execute(select(AlertRecordModel))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        attempts = (await session.execute(select(func.count(NotificationAttemptModel.id)))).scalar_one()
        assert runs == 1
        assert attempts == 1
        assert alert.content_hash == first_hash
        assert alert.version == first_version
        assert alert.last_seen_at >= first_seen

    wake.assert_not_awaited()


@pytest.mark.asyncio
async def test_same_firing_changed_hash_updates_snapshot_without_rca(
    session_factory, firing_payload
):
    async with session_factory() as session:
        await AlertService(session).ingest_alertmanager_payload(firing_payload)

    async with session_factory() as session:
        first = (await session.execute(select(AlertRecordModel))).scalar_one()
        first_hash = first.content_hash

    changed = _with_severity(firing_payload, "warning")
    wake = AsyncMock()
    with patch("aiops_its.alerts.service.publish_work_wakeup", wake):
        async with session_factory() as session:
            response = await AlertService(session).ingest_alertmanager_payload(changed)
            assert response.duplicate == 1

    async with session_factory() as session:
        alert = (await session.execute(select(AlertRecordModel))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        attempts = (await session.execute(select(func.count(NotificationAttemptModel.id)))).scalar_one()
        assert runs == 1
        assert attempts == 1
        assert alert.severity == "warning"
        assert alert.content_hash != first_hash

    wake.assert_not_awaited()


@pytest.mark.asyncio
async def test_firing_to_resolved_enqueues_resolved_attempt(session_factory, firing_payload):
    async with session_factory() as session:
        await AlertService(session).ingest_alertmanager_payload(firing_payload)

    resolved = _with_status(firing_payload, "resolved")
    wake = AsyncMock()
    with patch("aiops_its.alerts.service.publish_work_wakeup", wake):
        async with session_factory() as session:
            response = await AlertService(session).ingest_alertmanager_payload(resolved)
            assert response.resolved == 1

    async with session_factory() as session:
        alert = (await session.execute(select(AlertRecordModel))).scalar_one()
        attempts = (await session.execute(select(NotificationAttemptModel))).scalars().all()
        phases = sorted(a.phase for a in attempts)
        assert alert.status == "RESOLVED"
        assert phases == [
            NotificationPhase.INITIAL.value,
            NotificationPhase.RESOLVED.value,
        ]
        resolved_attempt = next(
            a for a in attempts if a.phase == NotificationPhase.RESOLVED.value
        )
        assert resolved_attempt.state == NotificationState.PENDING.value

    kinds = set()
    for call in wake.await_args_list:
        kinds.update(arg for arg in call.args[1:] if isinstance(arg, WorkKind))
    assert kinds == {WorkKind.NOTIFICATION}


@pytest.mark.asyncio
async def test_same_resolved_enqueues_no_work(session_factory, firing_payload):
    async with session_factory() as session:
        service = AlertService(session)
        await service.ingest_alertmanager_payload(firing_payload)
        await service.ingest_alertmanager_payload(_with_status(firing_payload, "resolved"))

    wake = AsyncMock()
    with patch("aiops_its.alerts.service.publish_work_wakeup", wake):
        async with session_factory() as session:
            response = await AlertService(session).ingest_alertmanager_payload(
                _with_status(firing_payload, "resolved")
            )
            assert response.duplicate == 1
            assert response.resolved == 0

    async with session_factory() as session:
        attempts = (await session.execute(select(func.count(NotificationAttemptModel.id)))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        assert attempts == 2  # INITIAL + RESOLVED from first resolve
        assert runs == 1

    wake.assert_not_awaited()


@pytest.mark.asyncio
async def test_resolved_to_firing_starts_next_rca_and_initial(session_factory, firing_payload):
    async with session_factory() as session:
        service = AlertService(session)
        await service.ingest_alertmanager_payload(firing_payload)
        await service.ingest_alertmanager_payload(_with_status(firing_payload, "resolved"))

    wake = AsyncMock()
    with patch("aiops_its.alerts.service.publish_work_wakeup", wake):
        async with session_factory() as session:
            response = await AlertService(session).ingest_alertmanager_payload(firing_payload)
            assert response.accepted == 1

    async with session_factory() as session:
        runs = list(
            (
                await session.execute(
                    select(RcaRunModel.analysis_version).order_by(RcaRunModel.analysis_version.asc())
                )
            ).scalars()
        )
        initials = (
            await session.execute(
                select(func.count(NotificationAttemptModel.id)).where(
                    NotificationAttemptModel.phase == NotificationPhase.INITIAL.value
                )
            )
        ).scalar_one()
        assert runs == [1, 2]
        assert initials == 2

    kinds = set()
    for call in wake.await_args_list:
        kinds.update(arg for arg in call.args[1:] if isinstance(arg, WorkKind))
    assert kinds == {WorkKind.RCA, WorkKind.NOTIFICATION}


@pytest.mark.asyncio
async def test_notification_enqueue_failure_rolls_back_alert_and_rca(
    session_factory, firing_payload
):
    async with session_factory() as session:
        service = AlertService(session)
        with patch.object(
            service.notification_repo,
            "save",
            side_effect=RuntimeError("forced notification failure"),
        ):
            with pytest.raises(RuntimeError, match="forced notification failure"):
                await service.ingest_alertmanager_payload(firing_payload)

    async with session_factory() as session:
        alerts = (await session.execute(select(func.count(AlertRecordModel.id)))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        attempts = (
            await session.execute(select(func.count(NotificationAttemptModel.id)))
        ).scalar_one()
        assert alerts == 0
        assert runs == 0
        assert attempts == 0


@pytest.mark.asyncio
async def test_retried_transaction_does_not_duplicate_work_rows(session_factory, firing_payload):
    """IntegrityError on first attempt rolls back; retry commits once."""
    calls = {"n": 0}
    original_commit = None

    async with session_factory() as session:
        service = AlertService(session)
        original_commit = session.commit

        async def flaky_commit():
            calls["n"] += 1
            if calls["n"] == 1:
                from sqlalchemy.exc import IntegrityError

                await session.rollback()
                raise IntegrityError("statement", {}, Exception("simulated"))
            return await original_commit()

        with patch.object(session, "commit", side_effect=flaky_commit):
            response = await service.ingest_alertmanager_payload(firing_payload)
            assert response.accepted == 1

    async with session_factory() as session:
        alerts = (await session.execute(select(func.count(AlertRecordModel.id)))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        attempts = (
            await session.execute(select(func.count(NotificationAttemptModel.id)))
        ).scalar_one()
        assert alerts == 1
        assert runs == 1
        assert attempts == 1
        assert calls["n"] == 2
