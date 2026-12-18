"""HTTP entry point for the read-only assistant stream."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from k8s_incident_agent.agent.chat.schemas import ChatRequest
from k8s_incident_agent.agent.chat.service import ChatRunService

chat_router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@chat_router.post("/stream")
async def stream_chat(request: Request, payload: ChatRequest) -> StreamingResponse:
    service: ChatRunService = request.app.state.chat_run_service
    return StreamingResponse(
        service.stream(payload),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "Deprecation": "true",
            "Link": '</api/v1/chat/sessions>; rel="successor-version"',
        },
    )
