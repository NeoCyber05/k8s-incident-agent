"""FastAPI routes for chat session CRUD, timeline inspection, and run streaming."""

from __future__ import annotations

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.chat_sessions.domain import ActorSource, ChatActor
from k8s_incident_agent.chat_sessions.repository import (
    SessionBusyError,
    SessionClosedError,
    SessionNotFoundError,
    SessionRepository,
)
from k8s_incident_agent.chat_sessions.schemas import (
    CreateSessionBody,
    SessionEventResponse,
    SessionListResponse,
    SessionResponse,
    SessionRunBody,
    UpdateSessionModelBody,
    UpdateScopeBody,
    event_to_response,
    scope_body_to_domain,
    session_to_response,
)
from k8s_incident_agent.chat_sessions.service import SessionChatService
from k8s_incident_agent.platform_kernel.database_mongo import get_db
from k8s_incident_agent.platform_kernel.mongo import commit_unit

chat_sessions_router = APIRouter(prefix="/api/v1/chat/sessions", tags=["chat_sessions"])

DEFAULT_ACTOR = ChatActor(source=ActorSource.WEB, actor_id="web-operator")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@chat_sessions_router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: CreateSessionBody,
    db: AsyncDatabase = Depends(get_db),
) -> SessionResponse:
    repo = SessionRepository(db)
    scope = scope_body_to_domain(body.scope)
    session = await repo.create_adhoc(
        actor_id=DEFAULT_ACTOR.actor_id,
        scope=scope,
        now=utc_now(),
    )
    if body.llm_selection is not None:
        session = await repo.update_llm_selection(
            session.id, DEFAULT_ACTOR, body.llm_selection.model_dump(), 0, utc_now()
        )
    await commit_unit(db)
    return session_to_response(session)


@chat_sessions_router.get("", response_model=SessionListResponse)
async def list_sessions(
    cursor: str | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    include_archived: bool = Query(False),
    kind: str | None = Query(None),
    scope_type: str | None = Query(None),
    db: AsyncDatabase = Depends(get_db),
) -> SessionListResponse:
    repo = SessionRepository(db)
    items, next_cursor = await repo.list_visible(
        actor=DEFAULT_ACTOR,
        cursor=cursor,
        limit=limit,
        include_archived=include_archived,
        kind=kind,
        scope_type=scope_type,
    )
    return SessionListResponse(
        items=[session_to_response(s) for s in items],
        next_cursor=next_cursor,
    )


@chat_sessions_router.get("/{session_id}", response_model=SessionResponse)
async def get_session(
    session_id: str,
    db: AsyncDatabase = Depends(get_db),
) -> SessionResponse:
    repo = SessionRepository(db)
    session = await repo.get(session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session {session_id} not found")
    return session_to_response(session)


@chat_sessions_router.patch("/{session_id}/scope", response_model=SessionResponse)
async def update_scope(
    session_id: str,
    body: UpdateScopeBody,
    db: AsyncDatabase = Depends(get_db),
) -> SessionResponse:
    repo = SessionRepository(db)
    scope = scope_body_to_domain(body.scope)
    session = await repo.update_scope(session_id, scope, utc_now())
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session {session_id} not found")
    await commit_unit(db)
    return session_to_response(session)


@chat_sessions_router.patch("/{session_id}/model", response_model=SessionResponse)
async def update_session_model(
    session_id: str, body: UpdateSessionModelBody, db: AsyncDatabase = Depends(get_db)
) -> SessionResponse:
    repo = SessionRepository(db)
    try:
        session = await repo.update_llm_selection(
            session_id=session_id,
            actor=DEFAULT_ACTOR,
            selection=body.selection.model_dump() if body.selection else None,
            expected_revision=body.expected_revision,
            now=utc_now(),
        )
    except SessionBusyError as exc:
        return JSONResponse(status_code=409, content={"code": "SESSION_BUSY", "active_run_id": exc.active_run_id})
    except SessionClosedError as exc:
        return JSONResponse(status_code=409, content={"code": "SESSION_CLOSED", "audit_url": exc.audit_url})
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        code = str(exc)
        if code == "MODEL_SELECTION_CONFLICT":
            return JSONResponse(status_code=409, content={"code": code, "detail": "Model selection changed"})
        if code == "MODEL_CONNECTION_DISABLED":
            return JSONResponse(status_code=409, content={"code": code, "detail": "AI connection disabled"})
        raise
    await commit_unit(db)
    return session_to_response(session)


@chat_sessions_router.post("/{session_id}/archive", response_model=SessionResponse)
async def archive_session(
    session_id: str,
    db: AsyncDatabase = Depends(get_db),
) -> SessionResponse:
    repo = SessionRepository(db)
    session = await repo.archive(session_id, utc_now())
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session {session_id} not found")
    await commit_unit(db)
    return session_to_response(session)


@chat_sessions_router.post("/{session_id}/activate", response_model=SessionResponse)
async def activate_session(
    session_id: str,
    db: AsyncDatabase = Depends(get_db),
) -> SessionResponse:
    repo = SessionRepository(db)
    session = await repo.activate(session_id, utc_now())
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session {session_id} not found")
    await commit_unit(db)
    return session_to_response(session)


@chat_sessions_router.get("/{session_id}/events", response_model=list[SessionEventResponse])
async def list_session_events(
    session_id: str,
    after_sequence: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncDatabase = Depends(get_db),
) -> list[SessionEventResponse]:
    repo = SessionRepository(db)
    session = await repo.get(session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session {session_id} not found")
    events = await repo.list_events(session_id, after_sequence=after_sequence, limit=limit)
    return [event_to_response(e) for e in events]


@chat_sessions_router.post("/{session_id}/runs/stream")
async def stream_session_run(
    session_id: str,
    body: SessionRunBody,
    request: Request,
):
    service: SessionChatService = request.app.state.session_chat_service
    try:
        prepared = await service.prepare(session_id, DEFAULT_ACTOR, body.message)
    except SessionBusyError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "code": "SESSION_BUSY",
                "active_run_id": exc.active_run_id,
                "detail": "Session has an active run in progress",
            },
        )
    except SessionClosedError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "code": "SESSION_CLOSED",
                "audit_url": exc.audit_url,
                "detail": "Session is closed",
            },
        )
    except SessionNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session {session_id} not found")

    return StreamingResponse(
        service.stream(prepared),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
