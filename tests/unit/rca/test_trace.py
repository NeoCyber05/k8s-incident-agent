import json

import pytest

from k8s_incident_agent.rca.trace import (
    TraceEvent,
    TraceEventDraft,
    TraceEventKind,
    TraceEventStatus,
    TraceRecorder,
    redact_trace_args,
)


def test_trace_recorder_orders_events_and_redacts_sensitive_args():
    recorder = TraceRecorder()
    draft = TraceEventDraft(
        phase="collect",
        kind=TraceEventKind.TOOL_ACTION,
        status=TraceEventStatus.COMPLETED,
        tool="query_loki_logs",
        args={
            "service": "orders",
            "authorization": "Bearer secret-value",
            "nested": {"api-key": "key-value"},
        },
    )

    first = recorder.record(draft)
    second = recorder.record(
        TraceEventDraft(
            phase="collect",
            kind=TraceEventKind.OBSERVATION,
            status=TraceEventStatus.COMPLETED,
            observation_summary="Found timeout pattern",
            evidence_ids=["ev-log-1"],
        )
    )

    assert [event.sequence for event in recorder.events] == [1, 2]
    assert first.id != second.id
    assert first.redacted_args == {
        "service": "orders",
        "authorization": "[REDACTED]",
        "nested": {"api-key": "[REDACTED]"},
    }
    assert second.evidence_ids == ["ev-log-1"]
    assert draft.args["authorization"] == "Bearer secret-value"


def test_trace_arg_redaction_bounds_strings_and_nesting():
    recorder = TraceRecorder()

    event = recorder.record(
        TraceEventDraft(
            phase="collect",
            kind=TraceEventKind.TOOL_ACTION,
            status=TraceEventStatus.RUNNING,
            args={
                "query": "x" * 5000,
                "level_1": {
                    "level_2": {
                        "level_3": {
                            "level_4": {"level_5": {"value": "too deep"}}
                        }
                    }
                },
                "note": "token=visible-secret",
            },
        )
    )

    assert len(event.redacted_args["query"].encode("utf-8")) <= 4096
    assert event.redacted_args["level_1"]["level_2"]["level_3"]["level_4"] == "[TRUNCATED]"
    assert "visible-secret" not in event.redacted_args["note"]


def test_trace_arg_redaction_produces_strict_json_for_non_finite_floats():
    redacted = redact_trace_args({
        "nan": float("nan"),
        "positive_infinity": float("inf"),
        "negative_infinity": float("-inf"),
    })

    assert redacted == {
        "nan": "[NON_FINITE]",
        "positive_infinity": "[NON_FINITE]",
        "negative_infinity": "[NON_FINITE]",
    }
    assert json.loads(json.dumps(redacted, allow_nan=False)) == redacted


def test_trace_recorder_rejects_non_positive_seed_sequences():
    invalid_seed = TraceEvent(
        id="trace-invalid",
        sequence=-1,
        phase="collect",
        kind=TraceEventKind.PHASE,
        status=TraceEventStatus.COMPLETED,
    )

    with pytest.raises(ValueError, match="strictly increasing positive"):
        TraceRecorder([invalid_seed])
