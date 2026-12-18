from datetime import datetime, timezone
from pathlib import Path
import pytest

from k8s_incident_agent.agent.tools import (
    AgentTool,
    ToolRegistry,
    QueryPrometheusTool,
    QueryLokiTool,
    SearchRunbooksTool,
    build_default_tool_registry,
)
from k8s_incident_agent.agent.tools.runbooks import RunbookDocument, RunbookRegistry, get_runbook_registry
from k8s_incident_agent.rca.evidence import EvidenceItem


class MockPromClient:
    def __init__(self, items=None):
        self.items = items if items is not None else [
            EvidenceItem(
                id="ev-metric-test",
                type="METRIC",
                query_template_id="http_requests_5xx_rate",
                parameters={"service": "checkout"},
                time_range={},
                checksum="abc",
                redacted_excerpt="5xx rate: 0.15",
            )
        ]

    async def query(self, template_id, params, start, end):
        return self.items


class MockLokiClient:
    def __init__(self, items=None):
        self.items = items if items is not None else [
            EvidenceItem(
                id="ev-log-test",
                type="LOG",
                query_template_id="error_logs",
                parameters={"service": "checkout"},
                time_range={},
                checksum="def",
                redacted_excerpt="Connection pool timeout",
            )
        ]

    async def query(self, template_id, params, start, end, log_type=None):
        return self.items


def test_tool_to_llm_schema():
    tool = QueryPrometheusTool(prom_client=MockPromClient())
    schema = tool.to_llm_schema()
    assert schema["type"] == "function"
    assert schema["function"]["name"] == "query_prometheus_metric"
    assert "parameters" in schema["function"]
    assert "template_id" in schema["function"]["parameters"]["properties"]


@pytest.mark.asyncio
async def test_query_prometheus_tool_success():
    tool = QueryPrometheusTool(prom_client=MockPromClient())
    result = await tool.safe_execute(
        template_id="http_requests_5xx_rate",
        service="checkout",
    )
    assert result.status == "success"
    assert len(result.evidence_items) == 1
    assert result.evidence_items[0].id == "ev-metric-test"


@pytest.mark.asyncio
async def test_query_prometheus_tool_empty():
    tool = QueryPrometheusTool(prom_client=MockPromClient(items=[]))
    result = await tool.safe_execute(
        template_id="http_requests_5xx_rate",
        service="unknown",
    )
    assert result.status == "empty"
    assert len(result.evidence_items) == 0


@pytest.mark.asyncio
async def test_query_loki_tool_success():
    tool = QueryLokiTool(loki_client=MockLokiClient())
    result = await tool.safe_execute(
        service="checkout",
        template_id="error_logs",
    )
    assert result.status == "success"
    assert len(result.evidence_items) == 1
    assert result.evidence_items[0].id == "ev-log-test"


@pytest.mark.asyncio
async def test_search_runbooks_tool_finds_doc():
    runbooks_dir = Path(__file__).resolve().parents[3] / "docs" / "runbooks"
    tool = SearchRunbooksTool(runbooks_dir=runbooks_dir)
    result = await tool.safe_execute(
        query="CrashLoopBackOff connection pool",
        service="checkout",
    )
    assert result.status == "success"
    assert len(result.evidence_items) >= 1
    assert "rb-k8s-crashloop-db-pool-01" in result.evidence_items[0].id


@pytest.mark.asyncio
async def test_search_runbooks_tool_no_match():
    runbooks_dir = Path(__file__).resolve().parents[3] / "docs" / "runbooks"
    tool = SearchRunbooksTool(runbooks_dir=runbooks_dir)
    result = await tool.safe_execute(
        query="completely_unrelated_query_12345",
        service="nonexistent_service",
    )
    assert result.status == "empty"


class FakeEmbedder:
    """Deterministic stand-in for RunbookEmbedder: vectors keyed by a marker substring."""

    timeout = 1.0

    async def embed(self, texts):
        vectors = []
        for text in texts:
            if "Xyz Database Latency" in text or text == "deliberately_matching_query_marker":
                vectors.append([1.0, 0.0])
            else:
                vectors.append([0.0, 1.0])
        return vectors


def _write_runbook(directory: Path, filename: str, *, id_: str, title: str) -> None:
    (directory / filename).write_text(
        f"---\nid: {id_}\ntitle: {title}\nservice: \"*\"\nsymptoms: []\ntags: []\nseverity: medium\n---\nBody content.",
        encoding="utf-8",
    )


@pytest.mark.asyncio
async def test_search_runbooks_tool_hybrid_finds_semantic_match_with_no_keyword_overlap(tmp_path):
    _write_runbook(tmp_path, "rb_target.md", id_="rb-target", title="Xyz Database Latency")
    _write_runbook(tmp_path, "rb_other.md", id_="rb-other", title="Totally Different Issue")

    tool = SearchRunbooksTool(runbooks_dir=tmp_path, embedder=FakeEmbedder())
    result = await tool.safe_execute(query="deliberately_matching_query_marker")

    assert result.status == "success"
    assert result.data["runbook_ids"] == ["rb-target"]


@pytest.mark.asyncio
async def test_search_runbooks_tool_embedder_failure_falls_back_to_keyword_only():
    runbooks_dir = Path(__file__).resolve().parents[3] / "docs" / "runbooks"

    class BrokenEmbedder:
        timeout = 1.0

        async def embed(self, texts):
            raise RuntimeError("embedder unreachable")

    tool = SearchRunbooksTool(runbooks_dir=runbooks_dir, embedder=BrokenEmbedder())
    result = await tool.safe_execute(
        query="CrashLoopBackOff connection pool",
        service="checkout",
    )
    assert result.status == "success"
    assert "rb-k8s-crashloop-db-pool-01" in result.evidence_items[0].id


def test_runbook_registry_skips_reparse_of_unchanged_file(tmp_path, monkeypatch):
    _write_runbook(tmp_path, "rb_a.md", id_="rb-a", title="A")
    registry = RunbookRegistry(tmp_path)

    calls = []
    original = RunbookDocument.from_file

    def counting_from_file(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(RunbookDocument, "from_file", staticmethod(counting_from_file))

    first = registry.get_all()
    second = registry.get_all()

    assert len(first) == 1 and len(second) == 1
    assert len(calls) == 1  # second get_all() served the unchanged file from cache
    assert first[0] is second[0]


def test_runbook_registry_reparses_on_content_change(tmp_path):
    path = tmp_path / "rb_a.md"
    _write_runbook(tmp_path, "rb_a.md", id_="rb-a", title="Old Title")
    import os
    os.utime(path, ns=(1_000_000_000, 1_000_000_000))

    registry = RunbookRegistry(tmp_path)
    first = registry.get_all()
    assert first[0].title == "Old Title"

    _write_runbook(tmp_path, "rb_a.md", id_="rb-a", title="New Title")
    os.utime(path, ns=(2_000_000_000, 2_000_000_000))

    second = registry.get_all()
    assert second[0].title == "New Title"


def test_runbook_registry_drops_deleted_files(tmp_path):
    _write_runbook(tmp_path, "rb_a.md", id_="rb-a", title="A")
    _write_runbook(tmp_path, "rb_b.md", id_="rb-b", title="B")
    registry = RunbookRegistry(tmp_path)
    assert len(registry.get_all()) == 2

    (tmp_path / "rb_b.md").unlink()
    remaining = registry.get_all()
    assert [doc.id for doc in remaining] == ["rb-a"]


def test_get_runbook_registry_is_singleton_per_directory(tmp_path):
    assert get_runbook_registry(tmp_path) is get_runbook_registry(tmp_path)


@pytest.mark.asyncio
async def test_tool_registry_execution():
    registry = build_default_tool_registry(
        prom_client=MockPromClient(),
        loki_client=MockLokiClient(),
    )
    assert len(registry.list_tools()) == 3

    result = await registry.execute(
        "query_prometheus_metric",
        template_id="http_requests_5xx_rate",
        service="checkout",
    )
    assert result.status == "success"

    unregistered = await registry.execute("nonexistent_tool")
    assert unregistered.status == "error"
