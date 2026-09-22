from datetime import datetime, timezone
from pathlib import Path
import pytest

from aiops_its.agent.tools import (
    AgentTool,
    ToolRegistry,
    QueryPrometheusTool,
    QueryLokiTool,
    SearchRunbooksTool,
    build_default_tool_registry,
)
from aiops_its.rca.evidence import EvidenceItem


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
