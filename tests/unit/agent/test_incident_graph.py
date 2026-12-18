from datetime import datetime, timezone

import pytest

from k8s_incident_agent.agent.incident.graph import run_incident_graph
from k8s_incident_agent.agent.tools import ToolResult
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.schemas import RcaAnalysisResult
from k8s_incident_agent.rca.trace import TraceEventKind, TraceEventStatus, TraceRecorder
from k8s_incident_agent.alerts.domain import AlertRecord


class FakeCollector:
    def __init__(self, bundle: EvidenceBundle):
        self.bundle = bundle
        self.service_registry = _Registry()

    async def collect(self, alert):
        return self.bundle


class _Registry:
    def resolve(self, service_id, environment, labels):
        return type(
            "Context",
            (),
            {
                "application_id": "test-app",
                "service_id": service_id,
                "environment": environment,
                "kind": "api",
                "dependencies": (),
                "resolution_rule": "service_id_or_alias",
                "resolution_confidence": 1.0,
                "metadata": {},
            },
        )()


class FakeProvider:
    def __init__(self, evidence_id: str, *, invalid_first: bool = False):
        self.evidence_id = evidence_id
        self.invalid_first = invalid_first
        self.calls = 0

    async def analyze(self, alert, bundle, feedback=None):
        self.calls += 1
        cited = "missing-evidence" if self.invalid_first and self.calls == 1 else self.evidence_id
        return RcaAnalysisResult.model_validate(
            {
                "summary": "A bounded test RCA.",
                "root_causes": [
                    {
                        "rank": 1,
                        "title": "Test cause",
                        "explanation": "The finding is backed by the collected item.",
                        "confidence": 0.8,
                        "evidence_ids": [cited],
                    }
                ],
                "suggested_actions": [],
                "missing_data": [],
                "overall_confidence": 0.8,
            }
        )


class FailingProvider:
    async def analyze(self, alert, bundle, feedback=None):
        raise RuntimeError("provider unavailable")


def _alert() -> AlertRecord:
    return AlertRecord.raise_alert(
        fingerprint="graph-test",
        alert_name="NewAlertName",
        service="checkout",
        environment="test",
        severity="critical",
        starts_at=datetime(2026, 8, 30, 10, tzinfo=timezone.utc),
    )


def _bundle(with_evidence: bool = True) -> EvidenceBundle:
    items = []
    if with_evidence:
        items = [
            EvidenceItem(
                id="ev-test-metric",
                type="METRIC",
                query_template_id="http_requests_5xx_rate",
                parameters={"service": "checkout"},
                time_range={},
                checksum="metric",
                redacted_excerpt="5xx rate=0.4",
            ),
            EvidenceItem(
                id="ev-test-log",
                type="LOG",
                query_template_id="error_logs",
                parameters={"service": "checkout"},
                time_range={},
                checksum="log",
                redacted_excerpt="timeout",
            ),
        ]
    return EvidenceBundle(alert_id="alert-1", window={}, items=items)


@pytest.mark.asyncio
async def test_graph_runs_specialists_and_validates_citations():
    provider = FakeProvider("ev-test-metric")
    result = await run_incident_graph(_alert(), FakeCollector(_bundle()), provider)

    assert result["status"] == "completed"
    finding_agents = [finding["agent"] for finding in result["findings"]]
    assert "metric_investigator" in finding_agents
    assert "log_investigator" in finding_agents
    assert "search_runbooks" in finding_agents
    assert provider.calls == 1
    assert result["service_context"]["application_id"] == "test-app"


@pytest.mark.asyncio
async def test_graph_retries_one_invalid_citation_then_completes():
    provider = FakeProvider("ev-test-metric", invalid_first=True)
    result = await run_incident_graph(_alert(), FakeCollector(_bundle()), provider)

    assert result["status"] == "completed"
    assert result["analysis_attempt"] == 2
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_graph_does_not_call_llm_without_evidence():
    provider = FakeProvider("ev-test-metric")
    result = await run_incident_graph(_alert(), FakeCollector(_bundle(False)), provider)

    assert result["status"] == "insufficient_data"
    assert provider.calls == 0


@pytest.mark.asyncio
async def test_graph_surfaces_provider_failure_as_failed_run():
    result = await run_incident_graph(_alert(), FakeCollector(_bundle()), FailingProvider())

    assert result["status"] == "failed"
    assert "provider unavailable" in result["error"]


@pytest.mark.asyncio
async def test_graph_react_loop_incorporates_runbook_evidence():
    # Verify that runbook evidence can be cited by the provider and passes validation
    runbook_evidence_id = "ev-runbook-rb-k8s-crashloop-db-pool-01"
    provider = FakeProvider(runbook_evidence_id)

    result = await run_incident_graph(_alert(), FakeCollector(_bundle()), provider)

    assert result["status"] == "completed"
    bundle = result["bundle"]
    # Verify runbook evidence item was collected into the bundle
    assert any(item.type == "RUNBOOK" for item in bundle.items)
    # Verify the cited runbook evidence was validated without errors
    assert result["validation_error"] is None
    assert result["analysis_result"].root_causes[0].evidence_ids == [runbook_evidence_id]


@pytest.mark.asyncio
async def test_graph_records_rationale_then_tool_action_then_observation():
    recorder = TraceRecorder()
    result = await run_incident_graph(
        _alert(),
        FakeCollector(_bundle()),
        FakeProvider("ev-test-metric"),
        trace_recorder=recorder,
    )

    kinds = [event.kind for event in recorder.events]
    rationale_index = kinds.index(TraceEventKind.RATIONALE)
    action_index = kinds.index(TraceEventKind.TOOL_ACTION)
    observation_index = kinds.index(TraceEventKind.OBSERVATION)
    assert rationale_index < action_index < observation_index
    assert recorder.events[action_index].tool == "search_runbooks"
    assert recorder.events[action_index].status == TraceEventStatus.RUNNING
    assert recorder.events[observation_index].status == TraceEventStatus.COMPLETED
    assert recorder.events[observation_index].evidence_ids
    assert result["trace_events"] is recorder.events


@pytest.mark.asyncio
async def test_graph_retains_failed_tool_event_with_redacted_safe_summary():
    class FailedToolRegistry:
        def get(self, name):
            return object() if name == "search_runbooks" else None

        async def execute(self, name, **kwargs):
            return ToolResult(
                status="error",
                summary="password=hunter2",
                error="token=private-token",
            )

    alert = _alert()
    alert.service = "checkout?token=private-token"
    recorder = TraceRecorder()
    result = await run_incident_graph(
        alert,
        FakeCollector(_bundle()),
        FakeProvider("ev-test-metric"),
        tool_registry=FailedToolRegistry(),
        trace_recorder=recorder,
    )

    action, observation = [
        event
        for event in recorder.events
        if event.tool == "search_runbooks"
    ]
    assert action.status == TraceEventStatus.RUNNING
    assert "private-token" not in repr(action.redacted_args)
    assert observation.status == TraceEventStatus.FAILED
    assert "hunter2" not in (observation.observation_summary or "")
    assert "private-token" not in (observation.observation_summary or "")
    assert result["status"] == "completed"
