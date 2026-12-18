"""REST API endpoints for Operational Targets."""

from __future__ import annotations

from typing import Any
from fastapi import APIRouter, HTTPException, Request

from k8s_incident_agent.targets.models import (
    OperationalTargetContext,
    OperationalTargetNotFound,
    OperationalTargetSummary,
    TargetNotFoundError,
)
from k8s_incident_agent.targets.resolver import OperationalTargetResolver

targets_router = APIRouter(prefix="/api/v1/targets", tags=["targets"])


def get_resolver(request: Request) -> OperationalTargetResolver:
    resolver = getattr(request.app.state, "target_resolver", None)
    if resolver is None:
        catalog = getattr(request.app.state, "application_catalog", None)
        resolver = OperationalTargetResolver(catalog=catalog)
        request.app.state.target_resolver = resolver
    return resolver


@targets_router.get("", response_model=list[OperationalTargetSummary])
async def list_targets(request: Request) -> list[OperationalTargetSummary]:
    """List operational summaries for all registered targets."""
    resolver = get_resolver(request)
    summaries = await resolver.list_targets()
    return list(summaries)


@targets_router.get("/{target_id}", response_model=OperationalTargetContext)
async def get_target(target_id: str, request: Request) -> OperationalTargetContext:
    """Get full operational context for a target."""
    resolver = get_resolver(request)
    try:
        return await resolver.resolve(target_id)
    except (OperationalTargetNotFound, TargetNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
