"""Unit tests for smart monitor documents mapping."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.detection.smart.documents import (
    deserialize_key,
    deserialize_result,
    new_smart_monitor_snapshot_document,
    new_smart_monitor_state_document,
    serialize_key,
    serialize_result,
    state_doc_to_alarm_state,
)
from k8s_incident_agent.detection.smart.models import (
    AlarmPhase,
    AlarmState,
    DataStatus,
    EvaluationResult,
    SeriesKey,
)
from k8s_incident_agent.detection.smart.repository import MonitorIdentity


def test_series_key_serialization_roundtrip():
    key = SeriesKey(
        source_id="src1",
        segment="seg1",
        environment="prod",
        application_id="app1",
        metric="cpu_usage",
        entity_id="node1",
        labels=(("instance", "i-123"), ("job", "node_exporter")),
    )
    serialized = serialize_key(key)
    deserialized = deserialize_key(serialized)
    assert deserialized == key


def test_evaluation_result_serialization_roundtrip():
    key = SeriesKey(
        source_id="src1",
        segment="seg1",
        environment="prod",
        application_id="app1",
        metric="cpu_usage",
        entity_id="node1",
    )
    res = EvaluationResult(
        key=key,
        monitor_id="mon-1",
        config_version="v1",
        model_version="m1",
        evaluated_at=1700000000.0,
        data_status=DataStatus.READY,
        anomalous=True,
        reason="spike detected",
        details={"score": 0.95},
    )
    serialized = serialize_result(res)
    deserialized = deserialize_result(serialized)
    assert deserialized.monitor_id == res.monitor_id
    assert deserialized.anomalous is True
    assert deserialized.details == {"score": 0.95}


def test_new_smart_monitor_state_doc_and_alarm_state():
    now = datetime(2026, 10, 12, 0, 0, tzinfo=timezone.utc)
    identity = MonitorIdentity(
        source_id="src1",
        segment="seg1",
        environment="prod",
        application_id="app1",
        monitor_id="mon1",
        entity_id="node1",
    )
    doc = new_smart_monitor_state_document(
        identity,
        worker_id="w1",
        claim_token="tok1",
        lease_expires_at=now,
        now=now,
    )
    assert doc["_id"]
    assert doc["source_id"] == "src1"
    assert doc["claim_token"] == "tok1"
    # Prior phase is None -> alarm_state is None
    assert state_doc_to_alarm_state(doc) is None

    # When phase is populated
    doc["phase"] = "FIRING"
    doc["metric"] = "cpu_usage"
    doc["anomalous_streak"] = 3
    alarm = state_doc_to_alarm_state(doc)
    assert alarm is not None
    assert alarm.phase == AlarmPhase.FIRING
    assert alarm.anomalous_streak == 3
