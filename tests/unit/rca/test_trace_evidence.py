from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from k8s_incident_agent.rca.traces import SpanSummary, TempoEvidenceClient, parse_otlp_trace, summarize_trace

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.rca.evidence import EvidenceCollector, EvidenceItem

FIXTURE = json.loads((Path(__file__).parents[2] / "fixtures" / "tempo" / "trace_error.json").read_text())
TRACE_ID = "00000000000000000000000000000001"


def test_parse_decodes_ids_durations_and_errors():
    spans = parse_otlp_trace(FIXTURE, TRACE_ID)
    db = next(s for s in spans if s.name == "db.query")
    assert db.span_id == "0000000000000002"
    assert db.parent_span_id == "0000000000000001"
    assert db.service == "sample-service"
    assert db.duration_ms == pytest.approx(3000.0)
    assert db.error and db.status_message == "DBConnectionPoolTimeout"


def test_summary_puts_deepest_error_first():
    text = summarize_trace(parse_otlp_trace(FIXTURE, TRACE_ID))
    first = text.splitlines()[1]
    assert "db.query" in first and "ROOT-ERROR" in first


def test_summary_does_not_tag_fast_spans_as_slow():
    fast_span = SpanSummary(
        trace_id=TRACE_ID,
        span_id="0000000000000099",
        parent_span_id=None,
        service="auth-service",
        name="validate",
        duration_ms=4.0,
        error=False,
        status_message="",
    )
    text = summarize_trace([fast_span], slow_ms=500)
    assert "SLOW" not in text
    assert "[OK] auth-service validate 4ms" in text


@pytest.mark.asyncio
async def test_collect_builds_trace_evidence_items():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/search":
            assert 'resource.service.name = "sample-service"' in request.url.params["q"]
            return httpx.Response(200, json={"traces": [{"traceID": TRACE_ID, "durationMs": 3100}]})
        assert request.url.path == f"/api/traces/{TRACE_ID}"
        return httpx.Response(200, json=FIXTURE)

    client = TempoEvidenceClient("http://tempo:3200", transport=httpx.MockTransport(handler))
    end = datetime(2025, 10, 4, 4, 1, tzinfo=timezone.utc)
    items = await client.collect("sample-service", end - timedelta(minutes=12), end)
    assert len(items) == 1
    item = items[0]
    assert item.type == "TRACE"
    assert item.id == f"ev-trace-sample-service-{TRACE_ID}"
    assert "db.query" in item.redacted_excerpt
    assert item.parameters["trace_id"] == TRACE_ID


class FakeTraces:
    def __init__(self, fail: bool = False):
        self.fail = fail

    async def collect(self, service, start, end):
        if self.fail:
            raise RuntimeError("tempo down")
        return [EvidenceItem(id="ev-trace-x", type="TRACE", query_template_id="t", parameters={"service": service},
                             time_range={}, checksum="c", redacted_excerpt="[ROOT-ERROR] x db.query 3000ms")]


def _alert():
    return AlertRecord.raise_alert(fingerprint="fp", alert_name="HighErrorRate", service="sample-service",
                                   environment="development", severity="critical",
                                   starts_at=datetime(2025, 10, 4, 4, 0, tzinfo=timezone.utc))


class Empty:
    async def query(self, *args, **kwargs):
        return []


@pytest.mark.asyncio
async def test_collector_adds_trace_items_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "TRACE_EVIDENCE_ENABLED", True)
    collector = EvidenceCollector(prom_client=Empty(), loki_client=Empty(), trace_client=FakeTraces())
    bundle = await collector.collect(_alert())
    assert any(item.type == "TRACE" for item in bundle.items)
    assert "ev-trace-x" in bundle.serialized_text()


@pytest.mark.asyncio
async def test_collector_marks_tempo_unavailable_on_failure(monkeypatch):
    monkeypatch.setattr(settings, "TRACE_EVIDENCE_ENABLED", True)
    collector = EvidenceCollector(prom_client=Empty(), loki_client=Empty(), trace_client=FakeTraces(fail=True))
    bundle = await collector.collect(_alert())
    assert "TEMPO" in bundle.unavailable_sources
