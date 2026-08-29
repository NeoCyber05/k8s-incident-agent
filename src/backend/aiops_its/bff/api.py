from typing import Any, Dict, List, Optional
import uuid
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.alerts.schemas import AlertItemSchema, AlertListResponse
from aiops_its.bff.sse import sse_broadcaster
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.platform_kernel.database import get_db_session
from aiops_its.platform_kernel.errors import NotFoundError
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.schemas import EvidenceSchema, RcaReportSchema, RcaRunDetailSchema

bff_router = APIRouter(prefix="/api/v1", tags=["bff"])


@bff_router.get("/alerts", response_model=AlertListResponse)
async def list_alerts(
    service: Optional[str] = Query(None),
    environment: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    cursor: Optional[str] = Query(None),
    session: AsyncSession = Depends(get_db_session),
):
    repo = AlertRepository(session)
    alerts, next_cursor, total = await repo.list_alerts(
        service=service,
        environment=environment,
        status=status,
        severity=severity,
        limit=limit,
        cursor=cursor,
    )

    items = [
        AlertItemSchema(
            id=a.id,
            fingerprint=a.fingerprint,
            alert_name=a.alert_name,
            service=a.service,
            environment=a.environment,
            severity=a.severity,
            status=a.status,
            starts_at=a.starts_at,
            ends_at=a.ends_at,
            labels=a.labels,
            annotations=a.annotations,
            received_at=a.received_at,
            version=a.version,
        )
        for a in alerts
    ]

    return AlertListResponse(items=items, next_cursor=next_cursor, total=total)


@bff_router.get("/alerts/{alert_id}")
async def get_alert_detail(
    alert_id: str,
    session: AsyncSession = Depends(get_db_session),
):
    alert_repo = AlertRepository(session)
    rca_repo = RcaRepository(session)
    notif_repo = NotificationRepository(session)

    alert = await alert_repo.get_by_id(alert_id)
    if not alert:
        raise NotFoundError(f"Alert {alert_id} not found")

    latest_run = await rca_repo.get_latest_run_for_alert(alert_id)
    notif = await notif_repo.get_by_alert_id(alert_id)

    latest_rca_data = None
    if latest_run:
        report_data = None
        if latest_run.report:
            report_data = {
                "id": latest_run.report.id,
                "summary": latest_run.report.summary,
                "root_causes": latest_run.report.root_causes,
                "suggested_actions": latest_run.report.suggested_actions,
                "missing_data": latest_run.report.missing_data,
                "overall_confidence": latest_run.report.overall_confidence,
                "created_at": latest_run.report.created_at.isoformat(),
            }

        latest_rca_data = {
            "id": latest_run.id,
            "analysis_version": latest_run.analysis_version,
            "state": latest_run.state.value,
            "provider": latest_run.provider,
            "model": latest_run.model,
            "started_at": latest_run.started_at.isoformat(),
            "completed_at": latest_run.completed_at.isoformat() if latest_run.completed_at else None,
            "error_code": latest_run.error_code,
            "report": report_data,
            "evidences": [
                {
                    "id": ev.id,
                    "type": ev.type,
                    "query_template_id": ev.query_template_id,
                    "parameters": ev.parameters,
                    "time_range": ev.time_range,
                    "checksum": ev.checksum,
                    "redacted_excerpt": ev.redacted_excerpt,
                    "parsed": ev.parsed,
                    "metadata": ev.metadata,
                    "freshness": ev.freshness.isoformat(),
                }
                for ev in latest_run.evidences
            ],
        }

    notif_data = None
    if notif:
        notif_data = {
            "id": notif.id,
            "channel": notif.channel.value,
            "state": notif.state.value,
            "attempt": notif.attempt,
            "provider_message_id": notif.provider_message_id,
            "last_error": notif.last_error,
            "created_at": notif.created_at.isoformat(),
            "updated_at": notif.updated_at.isoformat(),
        }

    return {
        "id": alert.id,
        "fingerprint": alert.fingerprint,
        "alert_name": alert.alert_name,
        "service": alert.service,
        "environment": alert.environment,
        "severity": alert.severity,
        "status": alert.status.value,
        "starts_at": alert.starts_at.isoformat(),
        "ends_at": alert.ends_at.isoformat() if alert.ends_at else None,
        "labels": alert.labels,
        "annotations": alert.annotations,
        "received_at": alert.received_at.isoformat(),
        "version": alert.version,
        "latest_rca": latest_rca_data,
        "notification": notif_data,
    }


@bff_router.get("/rca-runs/{run_id}", response_model=RcaRunDetailSchema)
async def get_rca_run_detail(
    run_id: str,
    session: AsyncSession = Depends(get_db_session),
):
    rca_repo = RcaRepository(session)
    run = await rca_repo.get_run_by_id(run_id)
    if not run:
        raise NotFoundError(f"RcaRun {run_id} not found")

    report_schema = None
    if run.report:
        report_schema = RcaReportSchema(
            id=run.report.id,
            run_id=run.report.run_id,
            summary=run.report.summary,
            root_causes=run.report.root_causes,
            suggested_actions=run.report.suggested_actions,
            missing_data=run.report.missing_data,
            overall_confidence=run.report.overall_confidence,
            schema_version=run.report.schema_version,
            created_at=run.report.created_at,
        )

    evidence_schemas = [
        EvidenceSchema(
            id=e.id,
            run_id=e.run_id,
            type=e.type,
            query_template_id=e.query_template_id,
            parameters=e.parameters,
            time_range=e.time_range,
            checksum=e.checksum,
            redacted_excerpt=e.redacted_excerpt,
            freshness=e.freshness,
            parsed=e.parsed,
            metadata=e.metadata,
        )
        for e in run.evidences
    ]

    return RcaRunDetailSchema(
        id=run.id,
        alert_id=run.alert_id,
        analysis_version=run.analysis_version,
        state=run.state,
        provider=run.provider,
        model=run.model,
        started_at=run.started_at,
        completed_at=run.completed_at,
        error_code=run.error_code,
        evidences=evidence_schemas,
        report=report_schema,
    )


@bff_router.post("/alerts/{alert_id}/reanalyze", status_code=status.HTTP_202_ACCEPTED)
async def reanalyze_alert(
    alert_id: str,
    idempotency_key: Optional[str] = Header(None),
    session: AsyncSession = Depends(get_db_session),
):
    alert_repo = AlertRepository(session)
    rca_repo = RcaRepository(session)

    alert = await alert_repo.get_by_id(alert_id, for_update=True)
    if not alert:
        raise NotFoundError(f"Alert {alert_id} not found")

    idempotent_run_id = None
    if idempotency_key:
        idempotent_run_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"aiops_its:reanalyze:{alert_id}:{idempotency_key}")
        )

    for retry in range(3):
        if idempotent_run_id:
            existing_run = await rca_repo.get_by_id(idempotent_run_id)
            if existing_run:
                return {
                    "status": "accepted",
                    "alert_id": alert_id,
                    "run_id": existing_run.id,
                    "analysis_version": existing_run.analysis_version,
                }

        next_version = await rca_repo.get_next_analysis_version(alert_id)
        new_run = RcaRun.create(alert_id=alert_id, analysis_version=next_version)
        if idempotent_run_id:
            new_run.id = idempotent_run_id

        try:
            await rca_repo.save_run(new_run)
            await session.flush()
            await session.commit()
        except IntegrityError:
            await session.rollback()
            if retry == 2:
                raise
            alert = await alert_repo.get_by_id(alert_id, for_update=True)
            if not alert:
                raise NotFoundError(f"Alert {alert_id} not found")
            continue

        return {
            "status": "accepted",
            "alert_id": alert_id,
            "run_id": new_run.id,
            "analysis_version": next_version,
        }

    raise RuntimeError("Reanalysis retry loop exhausted")


@bff_router.get("/stream")
async def stream_events(
    request: Request,
    topics: Optional[str] = Query(None),
):
    topic_list = [t.strip() for t in topics.split(",")] if topics else None
    return StreamingResponse(
        sse_broadcaster.subscribe(request, allowed_topics=topic_list),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
