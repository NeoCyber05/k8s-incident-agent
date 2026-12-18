from __future__ import annotations

from fastapi.testclient import TestClient

from k8s_incident_agent.agent.chat.provider import FakeChatModelProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision
from k8s_incident_agent.agent.chat.service import ChatRunService
from k8s_incident_agent.apps.api import create_app


class EmptyRegistry:
    def to_llm_tools(self):
        return []

    def get(self, name):
        return None


def test_chat_stream_route_returns_event_stream():
    app = create_app()
    app.state.chat_run_service = ChatRunService(
        provider=FakeChatModelProvider([ChatDecision(kind="respond", message="Đã kiểm tra.")]),
        tool_registry=EmptyRegistry(),
    )

    with TestClient(app) as client:
        response = client.post("/api/v1/chat/stream", json={"message": "Kiểm tra CPU", "target_id": "hotel-reservation"})

    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: run_started" in response.text
    assert "event: run_completed" in response.text


def test_chat_stream_route_rejects_blank_message():
    app = create_app()
    with TestClient(app) as client:
        response = client.post("/api/v1/chat/stream", json={"message": "  ", "target_id": "hotel-reservation"})

    assert response.status_code == 422


def test_chat_stream_route_rejects_missing_target_id():
    app = create_app()
    with TestClient(app) as client:
        response = client.post("/api/v1/chat/stream", json={"message": "Kiểm tra CPU"})

    assert response.status_code == 422
