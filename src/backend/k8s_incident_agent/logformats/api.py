"""Log-format wizard API: detect, preview, infer, save and connect custom log profiles.

Guarded by the integrations admin token, like the LLM settings. Writes swap
this process's registry immediately; other processes follow through the
registry watcher.
"""

from __future__ import annotations

import math
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.integrations.api import authenticate_integrations_admin
from k8s_incident_agent.logformats.detect import DetectResult, detect, suggest_llm
from k8s_incident_agent.logformats.infer_llm import LlmInferenceError, infer_with_llm, llm_target
from k8s_incident_agent.logformats.multiline import DEFAULT_MAX_LINES, infer_first_line_pattern, merge_records
from k8s_incident_agent.logformats.preview import PreviewResult, build_profile, run_preview
from k8s_incident_agent.logformats.registry import registry_holder
from k8s_incident_agent.logformats.safety import RateLimiter, SampleTooLargeError, bound_records, check_sample_size
from k8s_incident_agent.logformats.schemas import (
    LOG_TYPE_PATTERN,
    DetectRequest,
    InferRequest,
    PreviewRequest,
    SaveRequest,
    UpdateRequest,
    profile_view,
)
from k8s_incident_agent.logformats.snippets import render_snippets
from k8s_incident_agent.logformats.store import LogProfileConflictError, LogProfileNotFoundError, LogProfileStore
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from k8s_incident_agent.rca.log_profiles import LogProfile, LogProfileQueryError, redact_raw_text
from k8s_incident_agent.rca.service_registry import load_configured_service_registry

log_formats_router = APIRouter(
    prefix="/api/v1/log-formats",
    tags=["log-formats"],
    dependencies=[Depends(authenticate_integrations_admin)],
)

_sample_limiter = RateLimiter(per_minute=30)
_llm_limiter = RateLimiter(per_minute=10)
LogTypePath = Path(pattern=LOG_TYPE_PATTERN)


def get_known_services() -> list[str]:
    registry = load_configured_service_registry()
    return sorted(
        {descriptor.service_id for application in registry.applications.values() for descriptor in application.services}
    )


def _rate_limit(limiter: RateLimiter, request: Request) -> None:
    key = request.client.host if request.client else "unknown"
    retry_after = limiter.acquire(key)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Quá nhiều yêu cầu, hãy thử lại sau",
            headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
        )


def _check_size(text: str) -> None:
    try:
        check_sample_size(text)
    except SampleTooLargeError as exc:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)) from exc


def _builtin_services(log_type: str) -> list[str]:
    defaults = registry_holder().builtin.service_defaults
    return sorted(service for service, bound in defaults.items() if bound == log_type)


@log_formats_router.get("")
async def list_log_formats(db: AsyncDatabase = Depends(get_mongo_database)) -> dict:
    builtin = registry_holder().builtin
    items = [
        profile_view(profile, builtin=True, builtin_services=_builtin_services(profile.log_type))
        for profile in builtin.profiles.values()
    ]
    items += [profile_view(item.profile, builtin=False, stored=item) for item in await LogProfileStore(db).list()]
    return {"items": items}


@log_formats_router.get("/services")
async def list_services(services: list[str] = Depends(get_known_services)) -> dict:
    return {"items": services}


@log_formats_router.get("/llm-target")
async def get_llm_target() -> dict:
    return await llm_target()


@log_formats_router.post("/detect")
async def detect_format(body: DetectRequest, request: Request) -> dict:
    _rate_limit(_sample_limiter, request)
    _check_size(body.sample_text)
    lines = body.sample_text.splitlines()
    first_line_pattern = infer_first_line_pattern(lines)
    merged = merge_records(lines, first_line_pattern)
    records, truncated = bound_records([redact_raw_text(record) for record in merged])
    if not records:
        raise HTTPException(status_code=422, detail="Mẫu log trống")
    candidates = detect(records)
    return {
        "records": records,
        "truncated": truncated,
        "multiline": (
            {"first_line_pattern": first_line_pattern, "max_lines": DEFAULT_MAX_LINES} if first_line_pattern else None
        ),
        "candidates": candidates,
        "suggest_llm": suggest_llm(candidates),
    }


@log_formats_router.post("/preview")
async def preview_format(body: PreviewRequest, request: Request) -> PreviewResult:
    _rate_limit(_sample_limiter, request)
    _check_size("\n".join(body.records))
    try:
        return await run_preview(body.draft.to_draft(), body.records)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@log_formats_router.post("/infer-llm")
async def infer_format(body: InferRequest, request: Request) -> DetectResult:
    _rate_limit(_llm_limiter, request)
    _check_size("\n".join(body.records))
    try:
        return await infer_with_llm(body.records)
    except LlmInferenceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _validated_save(
    body: SaveRequest, known_services: list[str], db: AsyncDatabase, *, path_log_type: Optional[str]
) -> tuple[LogProfile, LogProfileStore]:
    _check_size("\n".join(body.sample_records))
    draft = body.draft.to_draft()
    if path_log_type is not None and draft.log_type != path_log_type:
        raise HTTPException(status_code=422, detail="log_type trong body phải trùng với đường dẫn")
    if draft.log_type in registry_holder().builtin.profiles:
        raise HTTPException(status_code=409, detail=f"{draft.log_type!r} là profile có sẵn (chỉ đọc); hãy đặt tên khác")
    unknown = sorted(set(body.services) - set(known_services))
    if unknown:
        raise HTTPException(status_code=422, detail=f"Service không tồn tại: {', '.join(unknown)}")
    try:
        profile = build_profile(draft)
        # The RCA parser reuses this expression, so it must also meet the preview time budget.
        await run_preview(draft, body.sample_records)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    store = LogProfileStore(db)
    conflicts = await store.bound_elsewhere(body.services, exclude_log_type=draft.log_type)
    if conflicts:
        detail = ", ".join(f"{service} → {log_type}" for service, log_type in sorted(conflicts.items()))
        raise HTTPException(status_code=409, detail=f"Service đã gắn profile khác: {detail}")
    return profile, store


@log_formats_router.post("", status_code=status.HTTP_201_CREATED)
async def create_log_format(
    body: SaveRequest,
    db: AsyncDatabase = Depends(get_mongo_database),
    known_services: list[str] = Depends(get_known_services),
) -> dict:
    profile, store = await _validated_save(body, known_services, db, path_log_type=None)
    try:
        stored = await store.create(
            profile, services=body.services, sample_records=body.sample_records, source=body.source.model_dump()
        )
    except LogProfileConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await registry_holder().reload(db)
    return profile_view(stored.profile, builtin=False, stored=stored, include_samples=True)


@log_formats_router.get("/{log_type}")
async def get_log_format(log_type: str = LogTypePath, db: AsyncDatabase = Depends(get_mongo_database)) -> dict:
    builtin = registry_holder().builtin.get(log_type)
    if builtin is not None:
        return profile_view(builtin, builtin=True, builtin_services=_builtin_services(log_type), include_samples=True)
    stored = await LogProfileStore(db).get(log_type)
    if stored is None:
        raise HTTPException(status_code=404, detail=f"Không có profile {log_type!r}")
    return profile_view(stored.profile, builtin=False, stored=stored, include_samples=True)


@log_formats_router.put("/{log_type}")
async def update_log_format(
    body: UpdateRequest,
    log_type: str = LogTypePath,
    db: AsyncDatabase = Depends(get_mongo_database),
    known_services: list[str] = Depends(get_known_services),
) -> dict:
    profile, store = await _validated_save(body, known_services, db, path_log_type=log_type)
    try:
        stored = await store.update(
            profile,
            services=body.services,
            sample_records=body.sample_records,
            source=body.source.model_dump(),
            expected_revision=body.expected_revision,
        )
    except LogProfileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"Không có profile {log_type!r}") from exc
    except LogProfileConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await registry_holder().reload(db)
    return profile_view(stored.profile, builtin=False, stored=stored, include_samples=True)


@log_formats_router.delete("/{log_type}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_log_format(
    log_type: str = LogTypePath,
    force: bool = Query(False),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> Response:
    if log_type in registry_holder().builtin.profiles:
        raise HTTPException(status_code=409, detail="Profile có sẵn không xoá được")
    store = LogProfileStore(db)
    stored = await store.get(log_type)
    if stored is None:
        raise HTTPException(status_code=404, detail=f"Không có profile {log_type!r}")
    if stored.services and not force:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Profile đang gắn với: {', '.join(stored.services)}. RCA của các service này sẽ quay về "
                "profile mặc định (raw_text). Gửi lại với force=true để xoá."
            ),
        )
    await store.delete(log_type)
    await registry_holder().reload(db)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@log_formats_router.get("/{log_type}/snippets")
async def get_snippets(
    log_type: str = LogTypePath,
    service: str = Query(min_length=1, max_length=128),
    environment: Optional[str] = Query(default=None, max_length=64),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict:
    profile = registry_holder().builtin.get(log_type)
    if profile is None:
        stored = await LogProfileStore(db).get(log_type)
        if stored is None:
            raise HTTPException(status_code=404, detail=f"Không có profile {log_type!r}")
        profile = stored.profile
    try:
        targets = render_snippets(profile, service=service, environment=environment or settings.ENVIRONMENT)
    except LogProfileQueryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"targets": targets}
