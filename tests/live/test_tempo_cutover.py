"""Opt-in Tempo acceptance, independent of database integration fixtures."""

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from k8s_incident_agent.agent.gala.models import IncidentScope
from k8s_incident_agent.agent.gala.providers import TargetTraceProvider
from k8s_incident_agent.agent.gala.topology import extract_trace_edges
from k8s_incident_agent.lab.application_catalog import ApplicationCatalog, TelemetrySource, TelemetrySourceCatalog


@pytest.mark.skipif(not os.getenv("TEMPO_CUTOVER_URL"), reason="Requires live Tempo and recent AIOpsLab traffic")
@pytest.mark.parametrize("application,service", [("hotel-reservation", "frontend"), ("social-network", "nginx-thrift")])
@pytest.mark.asyncio
async def test_live_scoped_tempo_traces_and_topology(application, service):
    root = Path(__file__).resolve().parents[2]
    catalog = ApplicationCatalog.from_directory(root / "config/lab/applications", root / "config/lab/telemetry_sources.yaml")
    sources = []
    for source in catalog.telemetry_sources.list_sources():
        document = source.model_dump(mode="json")
        for endpoint in document["trace_endpoints"].values():
            if endpoint["backend"] == "tempo":
                endpoint["url"] = os.environ["TEMPO_CUTOVER_URL"]
        sources.append(TelemetrySource.model_validate(document))
    catalog.telemetry_sources = TelemetrySourceCatalog(tuple(sources))
    spec = catalog.get(application)
    end = datetime.now(timezone.utc)
    result = await TargetTraceProvider(catalog).query(
        IncidentScope(application, "benchmark", spec.namespace, service), end - timedelta(minutes=5), end,
    )
    assert result.unavailable_reason is None, result.unavailable_reason
    assert result.spans, "No recent scoped traces; verify workload, sampling and collector export"
    assert all(s.source == "tempo" and s.service.namespace == spec.namespace for s in result.spans)
    edges = extract_trace_edges(result.spans)
    assert edges, "No cross-service parent-child evidence"
    assert all(e.source == "tempo" and e.evidence_ids for e in edges)
