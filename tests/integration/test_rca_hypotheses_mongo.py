"""RCA on MongoDB end to end: analyze a run, persist the hypothesis tree, read it back over the API."""

from datetime import datetime, timezone
import uuid

import httpx
import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.platform_kernel.mongo import commit_unit, rollback_unit
from k8s_incident_agent.rca.domain import RcaRun, RcaState
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.providers import FakeLlmProvider
from k8s_incident_agent.rca.repository import RcaRepository
from k8s_incident_agent.rca.service import RcaService


class SingleMetricCollector:
    async def collect(self, alert, trace_sink=None):
        return EvidenceBundle(
            alert_id=alert.id,
            window={},
            items=[
                EvidenceItem(
                    id="ev-metric-cpu",
                    type="METRIC",
                    query_template_id="cpu_saturation",
                    parameters={},
                    time_range={},
                    checksum="c1",
                    redacted_excerpt="flight-db cpu=0.98",
                )
            ],
        )


LLM_RESULT = {
    "summary": "CPU flight-db cạn kiệt làm truy vấn chậm.",
    "overall_confidence": 0.85,
    "root_causes": [
        {
            "rank": 1,
            "title": "CPU flight-db cạn kiệt",
            "explanation": "CPU đạt 98% trong khung cảnh báo.",
            "confidence": 0.85,
            "evidence_ids": ["ev-metric-cpu"],
        }
    ],
    "rejected_hypotheses": [
        {
            "title": "Khoá database quá mức",
            "reason": "Không có lock wait trong khung cảnh báo.",
            "counter_evidence_ids": ["ev-metric-cpu", "ev-never-collected"],
        }
    ],
}


async def _seed(mongo_db) -> tuple[AlertRecord, RcaRun]:
    alert = AlertRecord(
        id=str(uuid.uuid4()),
        fingerprint="fp-hypotheses",
        alert_name="HighLatency",
        service="flight-db",
        environment="production",
        severity="warning",
        status="FIRING",
        starts_at=datetime.now(timezone.utc),
    )
    await AlertRepository(mongo_db).save(alert)
    run = RcaRun.create(alert.id)
    await RcaRepository(mongo_db).save_run(run)
    return alert, run


async def test_unit_of_work_helpers_are_noops_on_a_mongo_database(mongo_db):
    # AsyncDatabase turns unknown attributes into collections, so a naive
    # `await db.commit()` raises TypeError; the helpers must skip it.
    await commit_unit(mongo_db)
    await rollback_unit(mongo_db)
    await commit_unit(None)


async def test_rca_run_on_mongo_persists_hypotheses_and_serves_them(mongo_db):
    alert, run = await _seed(mongo_db)
    service = RcaService(
        db=mongo_db,
        evidence_collector=SingleMetricCollector(),
        llm_provider=FakeLlmProvider(LLM_RESULT),
    )

    finished = await service.analyze_run(run.id)

    assert finished is not None and finished.state == RcaState.COMPLETED
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        detail = await client.get(f"/api/v1/alerts/{alert.id}")
        run_detail = await client.get(f"/api/v1/rca-runs/{run.id}")

    assert detail.status_code == 200
    hypotheses = detail.json()["latest_rca"]["report"]["hypotheses"]
    assert [(item["id"], item["status"]) for item in hypotheses] == [
        ("hyp-rc-1", "VALIDATED"),
        ("hyp-rejected-1", "INVALIDATED"),
    ]
    persisted_ids = {item["id"] for item in detail.json()["latest_rca"]["evidences"]}
    # Citations to evidence that was never collected are dropped, the rest map to persisted IDs.
    assert set(hypotheses[1]["counter_evidence_ids"]) <= persisted_ids
    assert len(hypotheses[1]["counter_evidence_ids"]) == 1
    assert run_detail.status_code == 200
    assert [item["status"] for item in run_detail.json()["report"]["hypotheses"]] == ["VALIDATED", "INVALIDATED"]
