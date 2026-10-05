"""ITS topology-aware correlation and inhibition through the real webhook path."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.apps.api import create_app
from aiops_its.chat_sessions.persistence import IncidentAlertModel, IncidentCaseModel
from aiops_its.its.incidents import SUPERSEDED_ERROR_CODE, notifications_suppressed
from aiops_its.notifications.persistence import NotificationAttemptModel
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.persistence import RcaRunModel

STARTS_AT = "2026-09-28T08:00:00Z"

ALERTS = {
    "cb01_power": ("fp-cb01-power", "ITSCabinetPowerFailure", "CB-01", {"cabinet_id": "CB-01", "site": "nga-tu-so"}),
    "cam01_off": (
        "fp-cam01-off",
        "ITSCameraOffline",
        "CAM-01",
        {"device_id": "CAM-01", "cabinet_id": "CB-01", "site": "nga-tu-so", "device_type": "camera"},
    ),
    "cam02_off": (
        "fp-cam02-off",
        "ITSCameraOffline",
        "CAM-02",
        {"device_id": "CAM-02", "cabinet_id": "CB-01", "site": "nga-tu-so", "device_type": "camera"},
    ),
    "cam03_off": (
        "fp-cam03-off",
        "ITSCameraOffline",
        "CAM-03",
        {"device_id": "CAM-03", "cabinet_id": "CB-02", "site": "nga-tu-vong", "device_type": "camera"},
    ),
}


def its_item(key: str, status: str = "firing", ends_at: str | None = None) -> dict:
    fingerprint, alert_name, service, extra = ALERTS[key]
    return {
        "status": status,
        "labels": {
            "alertname": alert_name,
            "service": service,
            "environment": "development",
            "severity": "critical",
            "domain": "its",
            "application_id": "its-traffic-network",
            **extra,
        },
        "annotations": {"summary": f"{alert_name} on {service}"},
        "startsAt": STARTS_AT,
        "endsAt": ends_at,
        "fingerprint": fingerprint,
    }


@pytest.fixture
async def its_app(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    monkeypatch.setattr(settings, "ITS_SYMPTOM_PROMOTION_GRACE_SECONDS", 60)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app(session_factory=session_factory)
    with TestClient(app) as client:
        yield client, session_factory
    await engine.dispose()


def post(client: TestClient, *items: dict) -> None:
    response = client.post(
        "/api/v1/webhooks/alertmanager",
        json={"status": "firing", "alerts": list(items)},
        headers={"Authorization": f"Bearer {settings.WEBHOOK_SECRET}"},
    )
    assert response.status_code == 202, response.text


async def count(session, model, *where) -> int:
    stmt = select(func.count()).select_from(model)
    for clause in where:
        stmt = stmt.where(clause)
    return await session.scalar(stmt)


async def alert_id(session, key: str) -> str:
    return await session.scalar(
        select(AlertRecordModel.id).where(AlertRecordModel.fingerprint == ALERTS[key][0])
    )


async def runs_for(session, key: str) -> list[RcaRunModel]:
    return list(
        (await session.scalars(select(RcaRunModel).where(RcaRunModel.alert_id == await alert_id(session, key)))).all()
    )


async def initial_notifications(session, key: str) -> list[NotificationAttemptModel]:
    return list(
        (
            await session.scalars(
                select(NotificationAttemptModel).where(
                    NotificationAttemptModel.alert_id == await alert_id(session, key),
                    NotificationAttemptModel.phase == "INITIAL",
                )
            )
        ).all()
    )


async def test_power_cascade_yields_one_incident_one_rca_one_page(its_app):
    client, session_factory = its_app
    post(client, its_item("cb01_power"))
    post(client, its_item("cam01_off"))
    post(client, its_item("cam02_off"))

    async with session_factory() as session:
        assert await count(session, IncidentCaseModel) == 1
        assert await count(session, IncidentAlertModel) == 3
        assert await count(session, RcaRunModel) == 1
        assert await count(session, NotificationAttemptModel) == 1
        assert len(await runs_for(session, "cb01_power")) == 1

        incident = await session.scalar(select(IncidentCaseModel))
        assert incident.correlation_key == "topology:its-traffic-network:nga-tu-so"
        assert incident.title.startswith("Ngã Tư Sở · CB-01")
        its_state = incident.context_snapshot["its"]
        cam01 = await alert_id(session, "cam01_off")
        assert its_state["roles"][cam01]["role"] == "symptom"
        assert its_state["roles"][cam01]["rule"] == "cabinet_power_outage"
        assert its_state["root_nodes"] == ["CB-01"]
        assert its_state["blast_radius"]["devices"] == ["CAM-01", "CAM-02", "IOT-01"]
        assert await notifications_suppressed(session, cam01) is True
        assert await notifications_suppressed(session, await alert_id(session, "cb01_power")) is False


async def test_single_batch_delivery_is_equivalent(its_app):
    client, session_factory = its_app
    post(client, its_item("cam02_off"), its_item("cb01_power"), its_item("cam01_off"))
    async with session_factory() as session:
        assert await count(session, IncidentCaseModel) == 1
        queued = await count(session, RcaRunModel, RcaRunModel.state == "QUEUED")
        pending = await count(session, NotificationAttemptModel, NotificationAttemptModel.state == "PENDING")
        assert queued == 1
        assert pending == 1
        assert [run.state for run in await runs_for(session, "cb01_power")] == ["QUEUED"]


async def test_out_of_order_children_are_demoted_when_parent_arrives(its_app):
    client, session_factory = its_app
    post(client, its_item("cam01_off"))
    post(client, its_item("cam02_off"))

    async with session_factory() as session:
        assert await count(session, RcaRunModel, RcaRunModel.state == "QUEUED") == 2

    post(client, its_item("cb01_power"))

    async with session_factory() as session:
        assert await count(session, IncidentCaseModel) == 1
        for key in ("cam01_off", "cam02_off"):
            (run,) = await runs_for(session, key)
            assert run.state == "FAILED" and run.error_code == SUPERSEDED_ERROR_CODE
            assert [item.state for item in await initial_notifications(session, key)] == ["SUPERSEDED"]
        assert [run.state for run in await runs_for(session, "cb01_power")] == ["QUEUED"]
        assert [item.state for item in await initial_notifications(session, "cb01_power")] == ["PENDING"]


async def test_isolated_camera_failure_is_its_own_root(its_app):
    client, session_factory = its_app
    post(client, its_item("cam02_off"))
    async with session_factory() as session:
        incident = await session.scalar(select(IncidentCaseModel))
        cam02 = await alert_id(session, "cam02_off")
        assert incident.context_snapshot["its"]["roles"][cam02]["role"] == "root"
        assert incident.context_snapshot["its"]["blast_radius"]["devices"] == ["CAM-02"]
        assert [run.state for run in await runs_for(session, "cam02_off")] == ["QUEUED"]


async def test_different_sites_do_not_merge(its_app):
    client, session_factory = its_app
    post(client, its_item("cb01_power"))
    post(client, its_item("cam03_off"))
    async with session_factory() as session:
        assert await count(session, IncidentCaseModel) == 2
        assert await count(session, RcaRunModel) == 2


async def test_symptom_is_promoted_only_after_cause_cleared_for_grace_period(its_app, monkeypatch):
    client, session_factory = its_app
    post(client, its_item("cb01_power"))
    post(client, its_item("cam01_off"))

    recently = (datetime.now(timezone.utc) - timedelta(seconds=20)).isoformat().replace("+00:00", "Z")
    post(client, its_item("cb01_power", status="resolved", ends_at=recently))
    post(client, its_item("cam01_off"))  # heartbeat: cause cleared 20s ago, grace 60s

    async with session_factory() as session:
        assert await runs_for(session, "cam01_off") == []

    monkeypatch.setattr(settings, "ITS_SYMPTOM_PROMOTION_GRACE_SECONDS", 5)
    post(client, its_item("cam01_off"))  # camera still down long after power returned

    async with session_factory() as session:
        runs = await runs_for(session, "cam01_off")
        assert [run.state for run in runs] == ["QUEUED"]
        assert [item.state for item in await initial_notifications(session, "cam01_off")] == ["PENDING"]
        assert await notifications_suppressed(session, await alert_id(session, "cam01_off")) is False

    post(client, its_item("cam01_off"))  # further heartbeats do not start more runs
    async with session_factory() as session:
        assert len(await runs_for(session, "cam01_off")) == 1


async def test_module_disabled_keeps_generic_fingerprint_correlation(its_app, monkeypatch):
    client, session_factory = its_app
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    post(client, its_item("cb01_power"))
    post(client, its_item("cam01_off"))
    async with session_factory() as session:
        assert await count(session, IncidentCaseModel) == 2
        assert await count(session, RcaRunModel) == 2
        keys = set((await session.scalars(select(IncidentCaseModel.correlation_key))).all())
        assert all(key.startswith("fingerprint:its-traffic-network:") for key in keys)
        titles = set((await session.scalars(select(IncidentCaseModel.title))).all())
        assert "CB-01 · ITSCabinetPowerFailure" in titles


async def test_blast_radius_and_topology_api(its_app):
    client, session_factory = its_app
    post(client, its_item("cb01_power"), its_item("cam01_off"))
    async with session_factory() as session:
        incident_id = await session.scalar(select(IncidentCaseModel.id))

    body = client.get(f"/api/v1/its/incidents/{incident_id}/blast-radius").json()
    assert body["root_nodes"] == ["CB-01"]
    assert body["blast_radius"]["devices"] == ["CAM-01", "CAM-02", "IOT-01"]
    assert body["sites"] == ["nga-tu-so"]
    assert {item["role"] for item in body["alerts"]} == {"root", "symptom"}
    assert client.get("/api/v1/its/incidents/missing/blast-radius").status_code == 404

    nodes = client.get("/api/v1/its/topology").json()["nodes"]
    cam = next(node for node in nodes if node["id"] == "CAM-01")
    assert cam["parents"] == ["SW-01"] and cam["geo"]["lat"] > 20


async def test_its_api_hidden_when_module_disabled(its_app, monkeypatch):
    client, _ = its_app
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    assert client.get("/api/v1/its/topology").status_code == 404


async def test_its_incident_list_summarises_roots_and_symptoms(its_app):
    client, _ = its_app
    post(client, its_item("cb01_power"), its_item("cam01_off"), its_item("cam02_off"))
    post(client, its_item("cam03_off"))
    incidents = client.get("/api/v1/its/incidents", params={"status": "OPEN"}).json()["incidents"]
    by_site = {item["sites"][0]: item for item in incidents}
    assert by_site["nga-tu-so"]["roots"] == ["ITSCabinetPowerFailure@CB-01"]
    assert by_site["nga-tu-so"]["symptom_count"] == 2
    assert by_site["nga-tu-vong"]["roots"] == ["ITSCameraOffline@CAM-03"]
    assert client.get("/api/v1/its/incidents", params={"status": "BOGUS"}).status_code == 422


async def test_field_state_endpoint_reports_health(its_app, monkeypatch):
    client, _ = its_app
    from aiops_its.its import live as live_module

    async def fake_query(url, **kwargs):
        return live_module.LiveFieldState(
            {
                "CB-01": {"its_cabinet_power_supply_ok": 0, "its_cabinet_ups_battery_ratio": 0},
                "CAM-01": {"its_device_up": 0},
                "CAM-03": {"its_device_up": 1, "its_camera_bitrate_kbps": 3000, "its_camera_bitrate_baseline_kbps": 3072},
            }
        )

    from aiops_its.its import health as health_module

    async def fake_trends(url, **kwargs):
        return health_module.FieldTrends({"CAM-03": {"availability": 1.0, "bitrate_slope": -1.0}})

    monkeypatch.setattr(live_module, "query_live_state", fake_query)
    monkeypatch.setattr(health_module, "query_trends", fake_trends)
    body = client.get("/api/v1/its/state").json()
    assert body["available"] is True
    assert body["nodes"]["CB-01"]["health"] == "offline"
    assert body["nodes"]["CAM-01"]["health"] == "offline"
    assert body["nodes"]["CAM-03"]["health"] == "online"
    assert body["nodes"]["CAM-03"]["metrics"]["its_camera_bitrate_kbps"] == 3000
    assert body["nodes"]["IOT-02"]["health"] == "unknown"
    assert "nga-tu-so" not in body["nodes"]
    assert body["nodes"]["CAM-01"]["score"] == 0
    assert body["nodes"]["IOT-02"]["score"] is None and body["nodes"]["IOT-02"]["grade"] == "unknown"
    (forecast,) = body["nodes"]["CAM-03"]["forecasts"]
    assert forecast["kind"] == "lens_degradation"
    assert forecast["eta_seconds"] == pytest.approx(1156.8)
    assert {item["key"] for item in body["nodes"]["CAM-03"]["components"]} >= {"availability", "image", "trend"}


async def test_field_state_endpoint_degrades_when_prometheus_is_down(its_app, monkeypatch):
    client, _ = its_app
    from aiops_its.its import live as live_module

    async def failing_query(url, **kwargs):
        raise RuntimeError("prometheus down")

    from aiops_its.its import health as health_module

    monkeypatch.setattr(live_module, "query_live_state", failing_query)
    monkeypatch.setattr(health_module, "query_trends", failing_query)
    body = client.get("/api/v1/its/state").json()
    assert body == {"observed_at": body["observed_at"], "available": False, "nodes": {}}


async def test_active_incidents_include_root_analysis_state(its_app):
    client, _ = its_app
    post(client, its_item("cb01_power"), its_item("cam01_off"))
    incidents = client.get("/api/v1/its/incidents", params={"status": "ACTIVE"}).json()["incidents"]
    (incident,) = incidents
    (root,) = incident["root_alerts"]
    assert root["alert_name"] == "ITSCabinetPowerFailure" and root["node_id"] == "CB-01"
    assert root["analysis"]["state"] == "QUEUED"
    assert root["analysis"]["summary"] is None


async def test_recovered_incident_reports_recovery_pending_with_close_time(its_app):
    client, _ = its_app
    ended = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    post(client, its_item("cb01_power"), its_item("cam01_off"))
    post(
        client,
        its_item("cb01_power", status="resolved", ends_at=ended),
        its_item("cam01_off", status="resolved", ends_at=ended),
    )
    (incident,) = client.get("/api/v1/its/incidents", params={"status": "ACTIVE"}).json()["incidents"]
    assert incident["status"] == "RECOVERY_PENDING"
    assert incident["close_after"] is not None


async def test_incident_title_follows_the_root_cause_not_the_first_alert(its_app):
    client, session_factory = its_app
    post(client, its_item("cam01_off"))
    async with session_factory() as session:
        assert (await session.scalar(select(IncidentCaseModel.title))) == "Ngã Tư Sở · CAM-01 · ITSCameraOffline"
    post(client, its_item("cb01_power"))
    async with session_factory() as session:
        assert (await session.scalar(select(IncidentCaseModel.title))) == "Ngã Tư Sở · CB-01 · ITSCabinetPowerFailure"
