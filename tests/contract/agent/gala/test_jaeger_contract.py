from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from aiops_its.agent.gala.identity import CanonicalIdentityResolver
from aiops_its.agent.gala.models import ServiceKey, TraceSpan


ROOT = Path(__file__).resolve().parents[4]
FIXTURE = ROOT / "tests" / "fixtures" / "telemetry" / "jaeger_traces.json"
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"


def _resolver() -> CanonicalIdentityResolver:
    return CanonicalIdentityResolver(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_names=("frontend", "catalog"),
    )


def test_jaeger_contract_maps_process_services_and_converts_span_units() -> None:
    from aiops_its.agent.gala.providers import parse_jaeger_traces

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))

    spans = parse_jaeger_traces(payload, _resolver())

    assert spans == (
        TraceSpan(
            trace_id=TRACE_ID,
            span_id="span-parent",
            parent_span_id=None,
            service=ServiceKey(
                "hotel-reservation", "benchmark", "test-hotel-reservation", "frontend"
            ),
            operation="GET /hotels",
            started_at=datetime(2024, 3, 9, 16, 0, 0, 123456, tzinfo=timezone.utc),
            duration_ms=8.0,
            error=False,
            evidence_id=f"jaeger:{TRACE_ID}:span-parent",
        ),
        TraceSpan(
            trace_id=TRACE_ID,
            span_id="span-child",
            parent_span_id="span-parent",
            service=ServiceKey(
                "hotel-reservation", "benchmark", "test-hotel-reservation", "catalog"
            ),
            operation="GET /hotels/42",
            started_at=datetime(2024, 3, 9, 16, 0, 1, 123456, tzinfo=timezone.utc),
            duration_ms=2.75,
            error=True,
            evidence_id=f"jaeger:{TRACE_ID}:span-child",
        ),
    )


def test_jaeger_parser_skips_unknown_services() -> None:
    from aiops_its.agent.gala.providers import parse_jaeger_traces

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["data"][0]["processes"]["p-frontend"]["serviceName"] = "unregistered-service"

    spans = parse_jaeger_traces(payload, _resolver())

    assert [span.span_id for span in spans] == ["span-child"]


def test_jaeger_parser_skips_ambiguous_service_aliases() -> None:
    from aiops_its.agent.gala.providers import parse_jaeger_traces

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    resolver = CanonicalIdentityResolver(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_names=("catalog",),
        aliases={"frontend": ("frontend-a", "frontend-b")},
    )

    spans = parse_jaeger_traces(payload, resolver)

    assert [span.span_id for span in spans] == ["span-child"]


def test_jaeger_parser_is_stable_when_input_order_changes() -> None:
    from aiops_its.agent.gala.providers import parse_jaeger_traces

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    reordered = json.loads(FIXTURE.read_text(encoding="utf-8"))
    reordered["data"][0]["spans"].reverse()

    spans = parse_jaeger_traces(payload, _resolver())

    assert parse_jaeger_traces(reordered, _resolver()) == spans
    assert [span.span_id for span in spans] == ["span-parent", "span-child"]


def test_jaeger_parser_skips_malformed_spans_without_losing_valid_spans() -> None:
    from aiops_its.agent.gala.providers import parse_jaeger_traces

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["data"][0]["spans"][0]["startTime"] = "not-an-integer"
    payload["data"][0]["spans"].extend(
        [
            None,
            {"spanID": "missing-required-fields"},
            {
                "traceID": TRACE_ID,
                "spanID": "missing-process",
                "operationName": "GET /orphan",
                "references": [],
                "startTime": 1710000002123456,
                "duration": 1000,
                "tags": [],
                "processID": "not-in-processes",
            },
        ]
    )

    spans = parse_jaeger_traces(payload, _resolver())

    assert [span.span_id for span in spans] == ["span-parent"]


def test_jaeger_parser_skips_out_of_range_timestamp_and_duration_values() -> None:
    from aiops_its.agent.gala.providers import parse_jaeger_traces

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    overflow_timestamp = deepcopy(payload["data"][0]["spans"][0])
    overflow_timestamp["spanID"] = "span-overflow-time"
    overflow_timestamp["startTime"] = 10**400
    overflow_duration = deepcopy(payload["data"][0]["spans"][0])
    overflow_duration["spanID"] = "span-overflow-duration"
    overflow_duration["duration"] = 10**400
    payload["data"][0]["spans"].extend([overflow_timestamp, overflow_duration])

    spans = parse_jaeger_traces(payload, _resolver())

    assert [span.span_id for span in spans] == ["span-parent", "span-child"]
