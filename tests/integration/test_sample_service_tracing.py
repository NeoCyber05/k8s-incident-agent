from __future__ import annotations

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from sample_service.app import create_app
from sample_service.tracing import setup_tracing


def _client():
    exporter = InMemorySpanExporter()
    tracer = setup_tracing("sample-service", "test", span_processor=SimpleSpanProcessor(exporter))
    return TestClient(create_app(tracer=tracer)), exporter


def test_work_emits_server_and_db_spans():
    client, exporter = _client()
    assert client.get("/work").status_code == 200
    names = {span.name for span in exporter.get_finished_spans()}
    assert {"GET /work", "db.query"} <= names


def test_high_error_marks_db_span_as_error():
    client, exporter = _client()
    client.post("/demo/failure-mode", json={"mode": "high_error"})
    client.get("/work")
    db = [s for s in exporter.get_finished_spans() if s.name == "db.query"][-1]
    server = [s for s in exporter.get_finished_spans() if s.name == "GET /work"][-1]
    assert db.status.status_code is StatusCode.ERROR
    assert server.status.status_code is StatusCode.ERROR
    assert db.parent.span_id == server.context.span_id
