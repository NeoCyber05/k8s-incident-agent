from collections.abc import Iterable
from typing import Any, Optional
import uuid
from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import StreamingResponse
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database

AsyncSession = Any

def get_db(request: Request) -> AsyncDatabase:
    if get_mongo_database in request.app.dependency_overrides:
        return request.app.dependency_overrides[get_mongo_database]()
    if getattr(request.app.state, "mongo_db", None) is not None:
        return request.app.state.mongo_db
    return get_mongo_database()

get_db_session = get_db

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.alerts.schemas import AlertItemSchema, AlertListResponse
from k8s_incident_agent.bff.sse import sse_broadcaster
from k8s_incident_agent.chat_sessions.repository import IncidentRepository, SessionRepository
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.llm.usage import execution_view
from k8s_incident_agent.platform_kernel.errors import NotFoundError
from k8s_incident_agent.rca.domain import RcaRun, RcaState
from k8s_incident_agent.rca.repository import RcaRepository
from k8s_incident_agent.rca.schemas import EvidenceSchema, RcaReportSchema, RcaRunDetailSchema
from k8s_incident_agent.rca.trace import trace_event_to_dict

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
    notifications = await notif_repo.list_by_alert_id(alert_id)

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
                "agent_thoughts": getattr(latest_run.report, "agent_thoughts", []) or [],
                "tool_calls": getattr(latest_run.report, "tool_calls", []) or [],
                "trace_events": [
                    trace_event_to_dict(event)
                    for event in getattr(latest_run.report, "trace_events", [])
                ],
                "hypotheses": getattr(latest_run.report, "hypotheses", []) or [],
                "created_at": latest_run.report.created_at.isoformat(),
            }

        latest_rca_data = {
            "id": latest_run.id,
            "analysis_version": latest_run.analysis_version,
            "state": latest_run.state.value,
            "provider": latest_run.provider,
            "model": latest_run.model,
            "llm_execution": execution_view(latest_run.llm_execution),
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

    notifications_data = [
        {
            "id": notif.id,
            "channel": notif.channel.value,
            "state": notif.state.value,
            "attempt": notif.attempt,
            "provider_message_id": notif.provider_message_id,
            "last_error": notif.last_error,
            "created_at": notif.created_at.isoformat(),
            "updated_at": notif.updated_at.isoformat(),
        }
        for notif in notifications
    ]

    incident_repo = IncidentRepository(session)
    session_repo = SessionRepository(session)
    incident = await incident_repo.get_current_for_alert(alert_id)
    incident_data = None
    if incident is not None:
        incident_session = await session_repo.get_by_incident(incident.id)
        incident_data = {
            "id": incident.id,
            "status": incident.status.value,
            "session_id": incident_session.id if incident_session is not None else None,
            "recovery_close_after": incident.close_after.isoformat() if incident.close_after else None,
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
        "notifications": notifications_data,
        "incident": incident_data,
        # Compatibility alias for clients that have not migrated yet.
        "notification": notifications_data[0] if notifications_data else None,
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
            agent_thoughts=getattr(run.report, "agent_thoughts", []) or [],
            tool_calls=getattr(run.report, "tool_calls", []) or [],
            trace_events=[
                trace_event_to_dict(event)
                for event in getattr(run.report, "trace_events", [])
            ],
            hypotheses=getattr(run.report, "hypotheses", []) or [],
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
        llm_execution=execution_view(run.llm_execution),
        started_at=run.started_at,
        completed_at=run.completed_at,
        error_code=run.error_code,
        evidences=evidence_schemas,
        report=report_schema,
    )


@bff_router.get("/rca-runs/{run_id}/trace")
async def get_rca_run_trace(run_id: str, session: AsyncSession = Depends(get_db_session)):
    from k8s_incident_agent.rca.live_trace import RcaTraceRepository

    return {"items": await RcaTraceRepository(session).list_for_run(run_id)}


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
            uuid.uuid5(uuid.NAMESPACE_URL, f"k8s_incident_agent:reanalyze:{alert_id}:{idempotency_key}")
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
        except DuplicateKeyError:
            # A concurrent reanalyze took this analysis_version; recompute and retry.
            if retry == 2:
                raise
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


def summarize_alerts(alerts: Iterable[Any], total: int) -> dict[str, int]:
    """Firing count plus severity breakdown of the firing alerts only."""
    firing = [a for a in alerts if getattr(a, "status", "") == "FIRING"]
    severities = [str(getattr(a, "severity", "")).lower() for a in firing]
    return {
        "total": total,
        "firing": len(firing),
        "critical": severities.count("critical"),
        "warning": severities.count("warning"),
    }


@bff_router.get("/dashboard/overview")
async def get_dashboard_overview(
    source_id: Optional[str] = Query(None, description="Validated telemetry source identifier"),
    application_id: Optional[str] = Query(None, description="Validated application identifier"),
    session: AsyncSession = Depends(get_db_session),
):
    """Aggregated SRE Observability overview: Golden Signals, Scrape Targets, Services Matrix."""
    from k8s_incident_agent.bff.telemetry import get_system_telemetry_snapshot
    telemetry = await get_system_telemetry_snapshot(
        source_id=source_id, application_id=application_id
    )

    alert_repo = AlertRepository(session)
    alerts, _, total_count = await alert_repo.list_alerts(limit=100)

    return {
        **telemetry,
        "alerts_summary": summarize_alerts(alerts, total_count),
    }


@bff_router.get("/telemetry/signals/{signal}/query_range")
async def get_canonical_signal_range(
    signal: str,
    application_id: str = Query(...),
    start: float = Query(...),
    end: float = Query(...),
    step: str = Query("15s"),
    source_id: Optional[str] = Query(None),
):
    from k8s_incident_agent.bff.telemetry import application_cpu_query, query_prometheus_range
    from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog

    application = load_configured_application_catalog().get(application_id)
    signal_map = {
        "traffic": application.signals.traffic,
        "errors": application.signals.errors,
        "latency_p95": application.signals.latency_p95,
        "saturation": application.signals.saturation,
    }
    if signal not in signal_map:
        raise NotFoundError(f"Canonical signal {signal} not found")
    query = (
        application_cpu_query(application.namespace)
        if signal == "saturation"
        else f'{signal_map[signal]}{{application="{application.application_id}"}}'
    )
    if signal == "errors":
        query = f"({query}) * 100"
    elif signal == "latency_p95":
        query = f"({query} == {query}) * 1000"
    result = await query_prometheus_range(
        query, start, end, step, source_id or application.telemetry_source
    )
    return {"status": "success", "signal": signal, "start": start, "end": end,
            "step": step, "result": result or []}


@bff_router.get("/telemetry/query_range")
async def get_telemetry_query_range(
    query: str = Query(..., description="PromQL range query expression"),
    start: float = Query(..., description="Start timestamp epoch seconds"),
    end: float = Query(..., description="End timestamp epoch seconds"),
    step: str = Query("15s", description="Prometheus step duration"),
    source_id: Optional[str] = Query(None, description="Validated telemetry source identifier"),
):
    """Proxy PromQL range query to Prometheus time-series database."""
    from k8s_incident_agent.bff.telemetry import query_prometheus_range
    series = await query_prometheus_range(
        query=query,
        start=start,
        end=end,
        step=step,
        source_id=source_id,
    )
    return {
        "status": "success",
        "query": query,
        "start": start,
        "end": end,
        "step": step,
        "result": series or [],
    }


@bff_router.get("/telemetry/logs")
async def get_telemetry_logs(
    query: str = Query(default='{service=~".+"}', description="LogQL query"),
    limit: int = Query(default=50, ge=1, le=200),
    start: Optional[int] = Query(None, description="Start time nanoseconds"),
    end: Optional[int] = Query(None, description="End time nanoseconds"),
):
    """Proxy LogQL query to Loki log aggregation engine."""
    from k8s_incident_agent.bff.telemetry import query_loki_logs_range
    logs = await query_loki_logs_range(query=query, start_ns=start, end_ns=end, limit=limit)
    return {
        "status": "success",
        "query": query,
        "count": len(logs),
        "items": logs,
    }
