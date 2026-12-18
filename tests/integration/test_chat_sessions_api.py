"""Integration tests for Chat Sessions API endpoints, timeline, and SSE streaming."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest
from tests.mongo_seed import flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit
import httpx

from k8s_incident_agent.agent.chat.provider import FakeChatModelProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision
from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.chat_sessions.domain import (
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
)
from k8s_incident_agent.chat_sessions.repository import SessionRepository

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
async def app_fixture(mongo_db, mongo_session_factory):
    factory = mongo_session_factory
    app = create_app(db=mongo_db)

    app.state.session_chat_service.provider = FakeChatModelProvider(
        [ChatDecision(kind="respond", message="Hệ thống đang hoạt động bình thường.")],
        answer="Hệ thống đang hoạt động bình thường.",
    )
    yield app, factory


@pytest.mark.asyncio
async def test_create_and_get_session(app_fixture):
    app, _ = app_fixture
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))
        assert res.status_code == 201
        data = res.json()
        assert data["kind"] == "ADHOC"
        assert data["status"] == "ACTIVE"
        assert data["scope"] == {
            "type": "SYSTEM",
            "target_id": None,
            "suite_id": None,
            "scenario_id": None,
            "lab_run_id": None,
        }
        assert data["created_by_source"] == "WEB"
        assert data["created_by_actor_id"] == "web-operator"
        session_id = data["id"]

        get_res = (await client.get(f"/api/v1/chat/sessions/{session_id}"))
        assert get_res.status_code == 200
        get_data = get_res.json()
        assert get_data["id"] == session_id


@pytest.mark.asyncio
async def test_create_target_and_lab_scope_sessions(app_fixture):
    app, _ = app_fixture
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res1 = (await client.post(
            "/api/v1/chat/sessions",
            json={"scope": {"type": "TARGET", "target_id": "hotel-reservation"}},
        ))
        assert res1.status_code == 201
        assert res1.json()["scope"]["type"] == "TARGET"
        assert res1.json()["scope"]["target_id"] == "hotel-reservation"

        res2 = (await client.post(
            "/api/v1/chat/sessions",
            json={
                "scope": {
                    "type": "LAB_SCENARIO",
                    "suite_id": "default",
                    "scenario_id": "hotel-fail",
                    "lab_run_id": "run-99",
                }
            },
        ))
        assert res2.status_code == 201
        assert res2.json()["scope"]["type"] == "LAB_SCENARIO"
        assert res2.json()["scope"]["scenario_id"] == "hotel-fail"


@pytest.mark.asyncio
async def test_update_scope(app_fixture):
    app, _ = app_fixture
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))
        session_id = res.json()["id"]

        patch_res = (await client.patch(
            f"/api/v1/chat/sessions/{session_id}/scope",
            json={"scope": {"type": "TARGET", "target_id": "frontend"}},
        ))
        assert patch_res.status_code == 200
        assert patch_res.json()["scope"]["type"] == "TARGET"
        assert patch_res.json()["scope"]["target_id"] == "frontend"


@pytest.mark.asyncio
async def test_archive_and_activate_session(app_fixture):
    app, _ = app_fixture
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))
        session_id = res.json()["id"]

        archive_res = (await client.post(f"/api/v1/chat/sessions/{session_id}/archive"))
        assert archive_res.status_code == 200
        assert archive_res.json()["status"] == "ARCHIVED"
        assert archive_res.json()["archive_after"] is not None

        activate_res = (await client.post(f"/api/v1/chat/sessions/{session_id}/activate"))
        assert activate_res.status_code == 200
        assert activate_res.json()["status"] == "ACTIVE"
        assert activate_res.json()["archive_after"] is None


@pytest.mark.asyncio
async def test_list_sessions_and_cursor_pagination(app_fixture):
    app, _ = app_fixture
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))
        (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))
        (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))

        page1 = (await client.get("/api/v1/chat/sessions?limit=2")).json()
        assert len(page1["items"]) == 2
        assert page1["next_cursor"] is not None

        page2 = (await client.get(f"/api/v1/chat/sessions?cursor={page1['next_cursor']}")).json()
        assert len(page2["items"]) == 1


@pytest.mark.asyncio
async def test_stream_session_run_and_events(app_fixture):
    app, _ = app_fixture
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))
        session_id = created.json()["id"]

        response = (await client.post(
            f"/api/v1/chat/sessions/{session_id}/runs/stream",
            json={"message": "Kiểm tra cảnh báo đang mở"},
        ))
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert f'"session_id":"{session_id}"' in response.text.replace(" ", "")
        assert "event: run_started" in response.text
        assert "event: run_completed" in response.text

        events_res = (await client.get(f"/api/v1/chat/sessions/{session_id}/events"))
        assert events_res.status_code == 200
        events = events_res.json()
        assert len(events) >= 2
        assert [e["sequence"] for e in events] == sorted(e["sequence"] for e in events)

        # Test after_sequence filter
        filtered_res = (await client.get(f"/api/v1/chat/sessions/{session_id}/events?after_sequence=1"))
        assert filtered_res.status_code == 200
        filtered_events = filtered_res.json()
        assert all(e["sequence"] > 1 for e in filtered_events)


@pytest.mark.asyncio
async def test_run_rejects_history_and_target_id(app_fixture):
    app, _ = app_fixture
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post("/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}}))
        session_id = created.json()["id"]

        res_history = (await client.post(
            f"/api/v1/chat/sessions/{session_id}/runs/stream",
            json={"message": "hi", "history": [{"role": "user", "content": "hi"}]},
        ))
        assert res_history.status_code == 422

        res_target = (await client.post(
            f"/api/v1/chat/sessions/{session_id}/runs/stream",
            json={"message": "hi", "target_id": "hotel-reservation"},
        ))
        assert res_target.status_code == 422


@pytest.mark.asyncio
async def test_stream_busy_error_returns_409(app_fixture):
    app, factory = app_fixture
    now_real = datetime.now(timezone.utc)
    async with factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), now_real)
        claim = await repo.claim_run(session.id, "web-operator", now_real, lease_seconds=3600)
        await flush(db)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = (await client.post(
            f"/api/v1/chat/sessions/{session.id}/runs/stream",
            json={"message": "test concurrent run"},
        ))
        assert res.status_code == 409
        body = res.json()
        assert body["code"] == "SESSION_BUSY"
        assert body["active_run_id"] == claim.run.id


@pytest.mark.asyncio
async def test_stream_closed_error_returns_409(app_fixture):
    app, factory = app_fixture
    now_real = datetime.now(timezone.utc)
    async with factory() as db:
        repo = SessionRepository(db)
        session = await repo.create_adhoc("web-operator", SessionScope(type=ScopeType.SYSTEM), now_real)
        await repo.close(session.id, now_real)
        await flush(db)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = (await client.post(
            f"/api/v1/chat/sessions/{session.id}/runs/stream",
            json={"message": "test closed session run"},
        ))
        assert res.status_code == 409
        body = res.json()
        assert body["code"] == "SESSION_CLOSED"
        assert body["audit_url"] == f"/assistant/{session.id}"
