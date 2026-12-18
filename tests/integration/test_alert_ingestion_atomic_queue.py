"""Atomic alert ingestion on MongoDB: Alert + RcaRun + NotificationAttempt in one transaction.

Workers are woken by change streams on the queue collections, so ingestion
itself publishes no wake-up hints.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from pymongo.errors import OperationFailure

from k8s_incident_agent.alerts.service import AlertService
from k8s_incident_agent.notifications.domain import NotificationPhase, NotificationState
from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema
from k8s_incident_agent.mongo_collections import all_collection_specs
from k8s_incident_agent.rca.domain import RcaState


@pytest.fixture
async def db(mongo_db):
    await ensure_schema(mongo_db, all_collection_specs())
    return mongo_db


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


async def _counts(db) -> tuple[int, int, int]:
    return (
        await db.alerts.count_documents({}),
        await db.rca_runs.count_documents({}),
        await db.notification_attempts.count_documents({}),
    )


async def test_new_firing_enqueues_alert_rca_and_initial(db, firing_payload):
    response = await AlertService(db).ingest_alertmanager_payload(firing_payload)
    assert response.accepted == 1

    alerts = await db.alerts.find({}).to_list(None)
    runs = await db.rca_runs.find({}).to_list(None)
    attempts = await db.notification_attempts.find({}).to_list(None)
    assert (len(alerts), len(runs), len(attempts)) == (1, 1, 1)
    assert runs[0]["state"] == RcaState.QUEUED.value
    assert attempts[0]["phase"] == NotificationPhase.INITIAL.value
    assert attempts[0]["state"] == NotificationState.PENDING.value
    assert attempts[0]["run_id"] == runs[0]["_id"]
    assert attempts[0]["alert_id"] == alerts[0]["_id"]
    assert alerts[0]["content_hash"]
    assert alerts[0]["last_seen_at"] is not None


async def test_same_firing_same_hash_updates_last_seen_only(db, firing_payload):
    await AlertService(db).ingest_alertmanager_payload(firing_payload)
    first = await db.alerts.find_one({})

    response = await AlertService(db).ingest_alertmanager_payload(firing_payload)
    assert response.duplicate == 1
    assert response.accepted == 0

    alert = await db.alerts.find_one({})
    assert await _counts(db) == (1, 1, 1)
    assert alert["content_hash"] == first["content_hash"]
    assert alert["version"] == first["version"]
    assert alert["last_seen_at"] >= first["last_seen_at"]


async def test_same_firing_changed_hash_updates_snapshot_without_rca(db, firing_payload):
    await AlertService(db).ingest_alertmanager_payload(firing_payload)
    first = await db.alerts.find_one({})

    response = await AlertService(db).ingest_alertmanager_payload(_with_severity(firing_payload, "warning"))
    assert response.duplicate == 1

    alert = await db.alerts.find_one({})
    assert await _counts(db) == (1, 1, 1)
    assert alert["severity"] == "warning"
    assert alert["content_hash"] != first["content_hash"]


async def test_firing_to_resolved_enqueues_resolved_attempt(db, firing_payload):
    await AlertService(db).ingest_alertmanager_payload(firing_payload)

    response = await AlertService(db).ingest_alertmanager_payload(_with_status(firing_payload, "resolved"))
    assert response.resolved == 1

    alert = await db.alerts.find_one({})
    attempts = await db.notification_attempts.find({}).to_list(None)
    assert alert["status"] == "RESOLVED"
    assert sorted(a["phase"] for a in attempts) == [NotificationPhase.INITIAL.value, NotificationPhase.RESOLVED.value]
    resolved_attempt = next(a for a in attempts if a["phase"] == NotificationPhase.RESOLVED.value)
    assert resolved_attempt["state"] == NotificationState.PENDING.value


async def test_same_resolved_enqueues_no_work(db, firing_payload):
    service = AlertService(db)
    await service.ingest_alertmanager_payload(firing_payload)
    await service.ingest_alertmanager_payload(_with_status(firing_payload, "resolved"))

    response = await AlertService(db).ingest_alertmanager_payload(_with_status(firing_payload, "resolved"))
    assert response.duplicate == 1
    assert response.resolved == 0

    assert await db.notification_attempts.count_documents({}) == 2  # INITIAL + RESOLVED from first resolve
    assert await db.rca_runs.count_documents({}) == 1


async def test_resolved_to_firing_starts_next_rca_and_initial(db, firing_payload):
    service = AlertService(db)
    await service.ingest_alertmanager_payload(firing_payload)
    await service.ingest_alertmanager_payload(_with_status(firing_payload, "resolved"))

    response = await AlertService(db).ingest_alertmanager_payload(firing_payload)
    assert response.accepted == 1

    versions = [doc["analysis_version"] async for doc in db.rca_runs.find({}).sort("analysis_version", 1)]
    initials = await db.notification_attempts.count_documents({"phase": NotificationPhase.INITIAL.value})
    assert versions == [1, 2]
    assert initials == 2


async def test_notification_enqueue_failure_rolls_back_alert_and_rca(db, firing_payload):
    service = AlertService(db)
    with patch.object(service, "_enqueue_notification_mongo", side_effect=RuntimeError("forced notification failure")):
        with pytest.raises(RuntimeError, match="forced notification failure"):
            await service.ingest_alertmanager_payload(firing_payload)

    # The alert and its RCA run were written in the same transaction, so nothing survives.
    assert await _counts(db) == (0, 0, 0)


async def test_retried_transaction_does_not_duplicate_work_rows(db, firing_payload):
    """A transient transaction error is retried by with_transaction and commits exactly once."""
    service = AlertService(db)
    original = service._enqueue_rca_mongo
    calls = {"n": 0}

    async def flaky_enqueue(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationFailure("simulated", code=112, details={"errorLabels": ["TransientTransactionError"]})
        return await original(*args, **kwargs)

    with patch.object(service, "_enqueue_rca_mongo", side_effect=flaky_enqueue):
        response = await service.ingest_alertmanager_payload(firing_payload)
        assert response.accepted == 1

    assert await _counts(db) == (1, 1, 1)
    assert calls["n"] == 2
