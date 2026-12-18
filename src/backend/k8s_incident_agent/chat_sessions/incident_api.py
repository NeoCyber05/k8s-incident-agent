"""Read-only HTTP API routes for Incident queue, summary, and detail."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.chat_sessions.incident_read import IncidentReadRepository
from k8s_incident_agent.chat_sessions.incident_schemas import (
    IncidentDetailResponse,
    IncidentListResponse,
    IncidentSummaryResponse,
)
from k8s_incident_agent.platform_kernel.database_mongo import get_db

incidents_router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


def _get_catalog(request: Request):
    catalog = getattr(request.app.state, "application_catalog", None)
    if catalog is None:
        try:
            from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
            catalog = load_configured_application_catalog()
        except Exception:
            catalog = None
    return catalog


@incidents_router.get("", response_model=IncidentListResponse)
async def list_incidents(
    request: Request,
    status: str | None = Query(None),
    severity: str | None = Query(None),
    subject_kind: str | None = Query(None),
    search: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = Query(None),
    db: AsyncDatabase = Depends(get_db),
) -> IncidentListResponse:
    catalog = _get_catalog(request)
    repo = IncidentReadRepository(db, catalog=catalog)
    return await repo.list(
        status_filter=status,
        severity_filter=severity,
        subject_kind_filter=subject_kind,
        search=search,
        limit=limit,
        cursor=cursor,
    )


@incidents_router.get("/summary", response_model=IncidentSummaryResponse)
async def get_incident_summary(
    request: Request,
    db: AsyncDatabase = Depends(get_db),
) -> IncidentSummaryResponse:
    catalog = _get_catalog(request)
    repo = IncidentReadRepository(db, catalog=catalog)
    return await repo.summary()


@incidents_router.get("/{incident_id}", response_model=IncidentDetailResponse)
async def get_incident_detail(
    incident_id: str,
    request: Request,
    db: AsyncDatabase = Depends(get_db),
) -> IncidentDetailResponse:
    catalog = _get_catalog(request)
    repo = IncidentReadRepository(db, catalog=catalog)
    detail = await repo.get_detail(incident_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )
    return detail
