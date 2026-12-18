"""Integration tests for incident read projection and read-only HTTP API."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import pytest
from tests.mongo_seed import seed, fetch, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit
import httpx

from k8s_incident_agent.alerts.persistence import AlertRecordModel
from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.chat_sessions.domain import IncidentStatus
from k8s_incident_agent.chat_sessions.persistence import (
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
)
from k8s_incident_agent.rca.persistence import RcaRunModel

NOW = datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
async def app_client(mongo_db, mongo_session_factory):
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, mongo_session_factory



def _make_alert(
    alert_id: str,
    fingerprint: str,
    severity: str = "warning",
    service: str = "hotel",
    labels: dict | None = None,
    status: str = "FIRING",
    starts_at: datetime = NOW,
) -> AlertRecordModel:
    return AlertRecordModel(
        id=alert_id,
        fingerprint=fingerprint,
        alert_name="TestAlert",
        service=service,
        environment="production",
        severity=severity,
        status=status,
        starts_at=starts_at,
        ends_at=None,
        labels=labels or {},
        annotations={},
        received_at=starts_at,
        last_seen_at=starts_at,
        content_hash=f"hash-{alert_id}",
        version=1,
    )


@pytest.mark.asyncio
async def test_incident_severity_calculation_and_resolution(app_client):
    client, session_factory = app_client
    t0 = NOW
    t1 = NOW + timedelta(minutes=1)
    t2 = NOW + timedelta(minutes=2)

    async with session_factory() as db:
        # Create 2 alerts: warning and critical
        a1 = _make_alert("a1", "fp-1", severity="warning", starts_at=t0)
        a2 = _make_alert("a2", "fp-2", severity="critical", starts_at=t1)
        await seed(db, [a1, a2])

        inc = IncidentCaseModel(
            id="inc-sev-1",
            correlation_key="external:hotel:INC-1",
            status=IncidentStatus.OPEN.value,
            title="Sự cố kiểm tra mức độ",
            primary_target_id="hotel-reservation",
            opened_at=t0,
            last_operational_activity_at=t1,
            activity_time_estimated=False,
        )
        await seed(db, inc)

        link1 = IncidentAlertModel(
            incident_id=inc.id,
            alert_id=a1.id,
            fingerprint=a1.fingerprint,
            attached_at=t0,
            resolved_at=None,
            last_seen_at=t0,
        )
        link2 = IncidentAlertModel(
            incident_id=inc.id,
            alert_id=a2.id,
            fingerprint=a2.fingerprint,
            attached_at=t1,
            resolved_at=None,
            last_seen_at=t1,
        )
        await seed(db, [link1, link2])
        await flush(db)

    # 1. Both firing -> severity is critical
    resp = (await client.get("/api/v1/incidents"))
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 1
    assert data["items"][0]["current_severity"] == "critical"

    # 2. Resolve critical alert -> severity becomes warning
    async with session_factory() as db:
        l2 = await fetch(db, IncidentAlertModel, (inc.id, a2.id))
        assert l2 is not None
        l2.resolved_at = t2
        await flush(db)

    resp = (await client.get("/api/v1/incidents"))
    assert resp.status_code == 200
    assert resp.json()["items"][0]["current_severity"] == "warning"

    # 3. Resolve warning alert -> all resolved -> RECOVERY_PENDING -> current_severity becomes unknown
    async with session_factory() as db:
        l1 = await fetch(db, IncidentAlertModel, (inc.id, a1.id))
        assert l1 is not None
        l1.resolved_at = t2 + timedelta(minutes=1)
        inc_row = await fetch(db, IncidentCaseModel, inc.id)
        assert inc_row is not None
        inc_row.status = IncidentStatus.RECOVERY_PENDING.value
        await flush(db)

    resp = (await client.get("/api/v1/incidents"))
    assert resp.status_code == 200
    assert resp.json()["items"][0]["current_severity"] == "unknown"


@pytest.mark.asyncio
async def test_open_case_with_no_firing_alerts_or_invalid_severity_is_unknown_and_sorts_after_info(app_client):
    client, session_factory = app_client

    async with session_factory() as db:
        # Create alerts for critical, warning, info, and none/resolved
        a_crit = _make_alert("a-crit", "fp-crit", severity="critical")
        a_warn = _make_alert("a-warn", "fp-warn", severity="warning")
        a_info = _make_alert("a-info", "fp-info", severity="info")
        a_res = _make_alert("a-res", "fp-res", severity="critical")
        await seed(db, [a_crit, a_warn, a_info, a_res])

        inc_crit = IncidentCaseModel(
            id="inc-crit", correlation_key="fingerprint:hotel:fp-crit",
            status=IncidentStatus.OPEN.value, title="Critical Case",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        inc_warn = IncidentCaseModel(
            id="inc-warn", correlation_key="fingerprint:hotel:fp-warn",
            status=IncidentStatus.OPEN.value, title="Warning Case",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        inc_info = IncidentCaseModel(
            id="inc-info", correlation_key="fingerprint:hotel:fp-info",
            status=IncidentStatus.OPEN.value, title="Info Case",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        inc_unknown = IncidentCaseModel(
            id="inc-unknown", correlation_key="fingerprint:hotel:fp-res",
            status=IncidentStatus.OPEN.value, title="Unknown Severity Case",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        await seed(db, [inc_crit, inc_warn, inc_info, inc_unknown])

        await seed(db, IncidentAlertModel(incident_id=inc_crit.id, alert_id=a_crit.id, fingerprint="fp-crit", attached_at=NOW))
        await seed(db, IncidentAlertModel(incident_id=inc_warn.id, alert_id=a_warn.id, fingerprint="fp-warn", attached_at=NOW))
        await seed(db, IncidentAlertModel(incident_id=inc_info.id, alert_id=a_info.id, fingerprint="fp-info", attached_at=NOW))
        # inc_unknown has only a resolved alert link
        await seed(db, IncidentAlertModel(
            incident_id=inc_unknown.id, alert_id=a_res.id, fingerprint="fp-res",
            attached_at=NOW, resolved_at=NOW + timedelta(minutes=1)
        ))
        await flush(db)

    resp = (await client.get("/api/v1/incidents"))
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 4
    severities = [item["current_severity"] for item in items]
    assert severities == ["critical", "warning", "info", "unknown"]


@pytest.mark.asyncio
async def test_lease_driven_updated_at_does_not_change_ordering(app_client):
    client, session_factory = app_client

    t_earlier = NOW
    t_later = NOW + timedelta(minutes=10)
    t_lease_fake = NOW + timedelta(hours=2)

    async with session_factory() as db:
        a1 = _make_alert("a1", "fp-1", severity="warning")
        a2 = _make_alert("a2", "fp-2", severity="warning")
        await seed(db, [a1, a2])

        # inc_a has higher operational activity (t_later), updated_at = t_later
        inc_a = IncidentCaseModel(
            id="inc-a", correlation_key="fingerprint:hotel:fp-1",
            status=IncidentStatus.OPEN.value, title="Incident A",
            opened_at=t_earlier, last_operational_activity_at=t_later,
            updated_at=t_later,
        )
        # inc_b has earlier operational activity (t_earlier), but worker lease updated_at = t_lease_fake
        inc_b = IncidentCaseModel(
            id="inc-b", correlation_key="fingerprint:hotel:fp-2",
            status=IncidentStatus.OPEN.value, title="Incident B",
            opened_at=t_earlier, last_operational_activity_at=t_earlier,
            updated_at=t_lease_fake,
        )
        await seed(db, [inc_a, inc_b])
        await seed(db, IncidentAlertModel(incident_id=inc_a.id, alert_id=a1.id, fingerprint="fp-1", attached_at=t_later))
        await seed(db, IncidentAlertModel(incident_id=inc_b.id, alert_id=a2.id, fingerprint="fp-2", attached_at=t_earlier))
        await flush(db)

    resp = (await client.get("/api/v1/incidents"))
    assert resp.status_code == 200
    ids = [item["id"] for item in resp.json()["items"]]
    assert ids == ["inc-a", "inc-b"]


@pytest.mark.asyncio
async def test_cursor_pagination_no_duplicates_and_validation(app_client):
    client, session_factory = app_client

    async with session_factory() as db:
        for i in range(5):
            alert = _make_alert(f"a-{i}", f"fp-{i}", severity="warning")
            await seed(db, alert)
            inc = IncidentCaseModel(
                id=f"inc-{i:02d}", correlation_key=f"fingerprint:hotel:fp-{i}",
                status=IncidentStatus.OPEN.value, title=f"Incident {i}",
                opened_at=NOW + timedelta(minutes=i),
                last_operational_activity_at=NOW + timedelta(minutes=i),
            )
            await seed(db, inc)
            await seed(db, IncidentAlertModel(incident_id=inc.id, alert_id=alert.id, fingerprint=alert.fingerprint, attached_at=NOW))
        await flush(db)

    # Page 1: limit 2
    r1 = (await client.get("/api/v1/incidents?limit=2"))
    assert r1.status_code == 200
    d1 = r1.json()
    assert len(d1["items"]) == 2
    assert d1["total"] == 5
    assert d1["next_cursor"] is not None

    # Page 2: limit 2
    r2 = (await client.get(f"/api/v1/incidents?limit=2&cursor={d1['next_cursor']}"))
    assert r2.status_code == 200
    d2 = r2.json()
    assert len(d2["items"]) == 2
    assert d2["next_cursor"] is not None

    # Page 3: limit 2 -> 1 remaining
    r3 = (await client.get(f"/api/v1/incidents?limit=2&cursor={d2['next_cursor']}"))
    assert r3.status_code == 200
    d3 = r3.json()
    assert len(d3["items"]) == 1
    assert d3["next_cursor"] is None

    all_ids = [item["id"] for item in d1["items"] + d2["items"] + d3["items"]]
    assert len(all_ids) == 5
    assert len(set(all_ids)) == 5  # No duplicates

    # Invalid cursor returns 422
    bad_resp = (await client.get("/api/v1/incidents?cursor=invalid!cursor"))
    assert bad_resp.status_code == 422


@pytest.mark.asyncio
async def test_one_alert_linked_to_two_incidents_detail_and_alert_shortcut(app_client):
    client, session_factory = app_client
    t0 = NOW
    t1 = NOW + timedelta(minutes=10)

    async with session_factory() as db:
        alert = _make_alert("shared-alert", "fp-shared", severity="critical", starts_at=t0)
        await seed(db, alert)

        # Older closed incident
        inc_closed = IncidentCaseModel(
            id="inc-old-closed", correlation_key="fingerprint:hotel:fp-old",
            status=IncidentStatus.CLOSED.value, title="Old Closed Incident",
            opened_at=t0, closed_at=t0 + timedelta(minutes=5),
            last_operational_activity_at=t0,
        )
        # Newer open incident
        inc_open = IncidentCaseModel(
            id="inc-new-open", correlation_key="fingerprint:hotel:fp-new",
            status=IncidentStatus.OPEN.value, title="New Open Incident",
            opened_at=t1, last_operational_activity_at=t1,
        )
        await seed(db, [inc_closed, inc_open])

        await seed(db, IncidentAlertModel(incident_id=inc_closed.id, alert_id=alert.id, fingerprint=alert.fingerprint, attached_at=t0))
        await seed(db, IncidentAlertModel(incident_id=inc_open.id, alert_id=alert.id, fingerprint=alert.fingerprint, attached_at=t1))
        await flush(db)

    # Detail of inc_closed only lists its own alert link
    r_closed = (await client.get(f"/api/v1/incidents/{inc_closed.id}"))
    assert r_closed.status_code == 200
    assert len(r_closed.json()["alerts"]) == 1
    assert r_closed.json()["alerts"][0]["id"] == "shared-alert"

    # Detail of inc_open only lists its own alert link
    r_open = (await client.get(f"/api/v1/incidents/{inc_open.id}"))
    assert r_open.status_code == 200
    assert len(r_open.json()["alerts"]) == 1
    assert r_open.json()["alerts"][0]["id"] == "shared-alert"

    # Alert shortcut prefers active incident (inc_open) over CLOSED
    r_alert = (await client.get(f"/api/v1/alerts/{alert.id}"))
    assert r_alert.status_code == 200
    assert r_alert.json()["incident"]["id"] == inc_open.id


@pytest.mark.asyncio
async def test_subject_provenance_and_correlation_labels(app_client):
    client, session_factory = app_client

    async with session_factory() as db:
        # Case 1: application in catalog matching primary_target_id
        a_app = _make_alert(
            "a-app", "fp-app",
            labels={"application_id": "hotel-reservation"},
            service="hotel",
        )
        inc_app = IncidentCaseModel(
            id="inc-app", correlation_key="external:hotel-reservation:INC-99",
            status=IncidentStatus.OPEN.value, title="App Case",
            primary_target_id="hotel-reservation",
            opened_at=NOW, last_operational_activity_at=NOW,
        )

        # Case 2: service fallback (no labels.application_id, or not in catalog)
        a_svc = _make_alert("a-svc", "fp-svc", labels={}, service="hotel")
        inc_svc = IncidentCaseModel(
            id="inc-svc", correlation_key="lab:hotel:scenario-1",
            status=IncidentStatus.OPEN.value, title="Service Fallback Case",
            primary_target_id="hotel",
            opened_at=NOW, last_operational_activity_at=NOW,
        )

        # Case 3: missing target_id
        a_none = _make_alert("a-none", "fp-none", labels={}, service="unknown-svc")
        inc_none = IncidentCaseModel(
            id="inc-none", correlation_key="alertmanager:none:group-1",
            status=IncidentStatus.OPEN.value, title="None Target Case",
            primary_target_id=None,
            opened_at=NOW, last_operational_activity_at=NOW,
        )

        # Case 4: unknown correlation rule format
        a_fp = _make_alert("a-fp", "fp-custom", labels={}, service="hotel")
        inc_fp = IncidentCaseModel(
            id="inc-fp", correlation_key="fingerprint:hotel:fp-custom",
            status=IncidentStatus.OPEN.value, title="Fingerprint Case",
            primary_target_id="hotel",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        inc_bad_corr = IncidentCaseModel(
            id="inc-bad-corr", correlation_key="legacy-custom-key-no-colon",
            status=IncidentStatus.OPEN.value, title="Bad Corr Case",
            primary_target_id="hotel",
            opened_at=NOW, last_operational_activity_at=NOW,
        )

        await seed(db, [a_app, a_svc, a_none, a_fp])
        await seed(db, [inc_app, inc_svc, inc_none, inc_fp, inc_bad_corr])
        await seed(db, IncidentAlertModel(incident_id=inc_app.id, alert_id=a_app.id, fingerprint="fp-app", attached_at=NOW))
        await seed(db, IncidentAlertModel(incident_id=inc_svc.id, alert_id=a_svc.id, fingerprint="fp-svc", attached_at=NOW))
        await seed(db, IncidentAlertModel(incident_id=inc_none.id, alert_id=a_none.id, fingerprint="fp-none", attached_at=NOW))
        await seed(db, IncidentAlertModel(incident_id=inc_fp.id, alert_id=a_fp.id, fingerprint="fp-custom", attached_at=NOW))
        await flush(db)

    # Check App Case
    r_app = (await client.get(f"/api/v1/incidents/{inc_app.id}"))
    assert r_app.status_code == 200
    d_app = r_app.json()
    assert d_app["primary_subject"]["kind"] == "application"
    assert d_app["primary_subject"]["id"] == "hotel-reservation"
    assert d_app["correlation_rule_label"] == "Gom nhóm theo khóa tương quan bên ngoài"

    # Check Service Fallback Case
    r_svc = (await client.get(f"/api/v1/incidents/{inc_svc.id}"))
    assert r_svc.status_code == 200
    d_svc = r_svc.json()
    assert d_svc["primary_subject"]["kind"] == "unknown"
    assert d_svc["primary_subject"]["id"] == "hotel"
    assert d_svc["correlation_rule_label"] == "Gom nhóm theo phiên bản lab"

    # Check None Target Case
    r_none = (await client.get(f"/api/v1/incidents/{inc_none.id}"))
    assert r_none.status_code == 200
    d_none = r_none.json()
    assert d_none["primary_subject"]["kind"] == "unknown"
    assert d_none["primary_subject"]["display_name"] == "chưa xác định đối tượng"
    assert d_none["correlation_rule_label"] == "Gom nhóm theo Alertmanager"

    # Check Fingerprint & Bad Corr
    r_fp = (await client.get(f"/api/v1/incidents/{inc_fp.id}"))
    assert r_fp.json()["correlation_rule_label"] == "Gom nhóm theo fingerprint cảnh báo"

    r_bad = (await client.get(f"/api/v1/incidents/{inc_bad_corr.id}"))
    assert r_bad.json()["correlation_rule_label"] == "chưa rõ quy tắc gom nhóm"


@pytest.mark.asyncio
async def test_summary_and_detail_contracts_and_404(app_client):
    client, session_factory = app_client

    async with session_factory() as db:
        a1 = _make_alert("a1", "fp-1", severity="critical")
        a2 = _make_alert("a2", "fp-2", severity="warning")
        await seed(db, [a1, a2])

        # Seed an RCA run on a1
        rca = RcaRunModel(
            id="rca-101",
            alert_id=a1.id,
            analysis_version=1,
            state="COMPLETED",
            started_at=NOW,
        )
        await seed(db, rca)

        inc_open = IncidentCaseModel(
            id="inc-sum-1", correlation_key="external:hotel:1",
            status=IncidentStatus.OPEN.value, title="Open Critical",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        inc_rec = IncidentCaseModel(
            id="inc-sum-2", correlation_key="external:hotel:2",
            status=IncidentStatus.RECOVERY_PENDING.value, title="Recovery Pending",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        inc_closed = IncidentCaseModel(
            id="inc-sum-3", correlation_key="external:hotel:3",
            status=IncidentStatus.CLOSED.value, title="Closed Case",
            opened_at=NOW, last_operational_activity_at=NOW,
        )
        await seed(db, [inc_open, inc_rec, inc_closed])

        await seed(db, IncidentAlertModel(incident_id=inc_open.id, alert_id=a1.id, fingerprint="fp-1", attached_at=NOW))
        await seed(db, IncidentAlertModel(incident_id=inc_rec.id, alert_id=a2.id, fingerprint="fp-2", attached_at=NOW))

        # Add chat session for inc_open
        chat_sess = ChatSessionModel(
            id="sess-100",
            incident_id=inc_open.id,
            kind="INCIDENT",
            status="ACTIVE",
            title="Chat Incident",
            created_by_source="SYSTEM",
            created_by_actor_id="system",
            last_activity_at=NOW,
        )
        await seed(db, chat_sess)
        await flush(db)

    # 1. Summary endpoint
    sum_resp = (await client.get("/api/v1/incidents/summary"))
    assert sum_resp.status_code == 200
    summary = sum_resp.json()
    assert summary["open_count"] == 1
    assert summary["recovery_pending_count"] == 1
    assert summary["closed_count"] == 1
    assert summary["critical_count"] == 1
    assert summary["warning_count"] == 0

    # 2. Detail endpoint
    detail_resp = (await client.get(f"/api/v1/incidents/{inc_open.id}"))
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["affected_subjects_status"] == "unknown"
    assert detail["session_id"] == "sess-100"
    assert len(detail["alerts"]) == 1
    assert detail["alerts"][0]["latest_rca_state"] == "COMPLETED"
    assert detail["alerts"][0]["latest_rca_run_id"] == "rca-101"

    # 3. 404 for missing incident
    not_found = (await client.get("/api/v1/incidents/missing-id"))
    assert not_found.status_code == 404
