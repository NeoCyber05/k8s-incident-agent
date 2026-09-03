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
import asyncio
import time
import httpx
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.schemas import EvidenceSchema, RcaReportSchema, RcaRunDetailSchema

logger = get_logger("aiops_its.bff.api")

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


async def _simulate_sample_service_workload(service_url: str, mode: str, duration: int):
    """Background task to enable failure mode on sample-service, generate traffic, and reset."""
    logger.info(f"Starting simulation on {service_url} (mode={mode}, duration={duration}s)")
    async with httpx.AsyncClient(timeout=5.0) as client:
        # 1. Enable failure mode
        try:
            await client.post(
                f"{service_url}/demo/failure-mode",
                json={"mode": mode, "enabled": True},
            )
            logger.info(f"Enabled failure mode {mode} on sample-service")
        except Exception as ex:
            logger.error(f"Failed to enable failure mode on sample-service: {ex}")
            return

        # 2. Continuous traffic burst to /work
        start_time = time.time()
        try:
            while time.time() - start_time < duration:
                req_tasks = [client.get(f"{service_url}/work") for _ in range(5)]
                await asyncio.gather(*req_tasks, return_exceptions=True)
                await asyncio.sleep(2)
        finally:
            # 3. Always reset back to normal
            try:
                await client.post(
                    f"{service_url}/demo/failure-mode",
                    json={"mode": "normal", "enabled": True},
                )
                logger.info("Reset sample-service failure mode to normal")
            except Exception as ex:
                logger.error(f"Failed to reset sample-service failure mode: {ex}")


AIOPSLAB_SCENARIOS = [
    {
        "id": "misconfig_app_hotel_res",
        "name": "Hotel Reservation: Application Misconfiguration",
        "app": "Hotel Reservation",
        "problem_id": "misconfig_app_hotel_res-detection-1",
        "service": "hotel-geo-service",
        "fault_type": "misconfig_app",
        "phase": "Detection / RCA",
        "severity": "critical",
        "description": "Lỗi sai cấu hình endpoint cơ sở dữ liệu trên dịch vụ Geo khiến các yêu cầu tìm kiếm khách sạn bị lỗi 500.",
        "expected_root_cause": "Misconfigured MongoDB connection string / parameter in geo service environment variables",
    },
    {
        "id": "k8s_target_port_misconfig",
        "name": "Social Network: Kubernetes TargetPort Mismatch",
        "app": "Social Network",
        "problem_id": "k8s_target_port-misconfig-detection-1",
        "service": "user-service",
        "fault_type": "k8s_target_port_misconfig",
        "phase": "Detection / Localization",
        "severity": "critical",
        "description": "Khai báo sai targetPort trong Service definition khiến Kubernetes định tuyến gRPC traffic vào cổng không hoạt động.",
        "expected_root_cause": "Kubernetes Service targetPort mismatch with container port 9090 on user-service pod",
    },
    {
        "id": "revoke_auth_mongodb",
        "name": "MongoDB Cluster: Privilege & Auth Revocation",
        "app": "MongoDB Cluster",
        "problem_id": "revoke_auth_mongodb-detection-1",
        "service": "mongodb-geo",
        "fault_type": "revoke_auth",
        "phase": "Detection / Analysis",
        "severity": "critical",
        "description": "Quyền đọc/ghi của application user trên replica set MongoDB bị thu hồi bất ngờ, gây lỗi Unauthorized.",
        "expected_root_cause": "Database user lost required readWrite role on hotel-reservation database",
    },
    {
        "id": "astronomy_shop_high_cpu",
        "name": "Astronomy Shop: Ad Service CPU Saturation",
        "app": "Astronomy Shop (OTel Demo)",
        "problem_id": "astronomy_shop_ad_service_high_cpu-detection-1",
        "service": "adservice",
        "fault_type": "high_cpu",
        "phase": "Detection / RCA",
        "severity": "warning",
        "description": "Quá trình tính toán quảng cáo lặp vô hạn đẩy mức sử dụng CPU lên 98%, gây nghẽn luồng xử lý gRPC.",
        "expected_root_cause": "Spinlock computation loop in AdService causing CPU throttling and latency spike",
    },
    {
        "id": "pod_failure_hotel_res",
        "name": "Hotel Reservation: Frontend Pod CrashLoopBackOff",
        "app": "Hotel Reservation",
        "problem_id": "pod_failure_hotel_res-detection-1",
        "service": "frontend",
        "fault_type": "pod_failure",
        "phase": "Detection / Mitigation",
        "severity": "critical",
        "description": "Pod Frontend gặp lỗi OOMKilled và liên tục khởi động lại, làm gián đoạn toàn bộ lưu lượng người dùng.",
        "expected_root_cause": "OOMKilled due to memory leak under high concurrent search traffic",
    },
]


@bff_router.get("/demo/benchmark-scenarios")
async def list_benchmark_scenarios():
    """Retrieve available benchmark simulation scenarios from AIOpsLab suite."""
    return {"items": AIOPSLAB_SCENARIOS, "total": len(AIOPSLAB_SCENARIOS)}


@bff_router.post("/demo/simulate-benchmark")
async def simulate_benchmark_scenario(
    scenario_id: str = Query(..., description="ID của kịch bản benchmark trong AIOpsLab"),
    environment: str = Query("production", description="Tên môi trường triển khai"),
    session: AsyncSession = Depends(get_db_session),
):
    """Trigger a realistic incident simulation based on AIOpsLab benchmark problems."""
    scenario = next((s for s in AIOPSLAB_SCENARIOS if s["id"] == scenario_id), None)
    if not scenario:
        raise HTTPException(
            status_code=404,
            detail=f"Kịch bản benchmark '{scenario_id}' không tồn tại trong danh mục AIOpsLab.",
        )

    from datetime import datetime, timezone
    import random
    from aiops_its.alerts.service import AlertService

    fp = f"aiopslab-{scenario['fault_type']}-{random.randint(1000, 9999)}"
    now_iso = datetime.now(timezone.utc).isoformat()
    alert_name = f"AIOpsLab_{scenario['fault_type'].replace('_', ' ').title().replace(' ', '')}"

    payload = {
        "version": "4",
        "groupKey": f"{{}}:{{alertname=\"{alert_name}\", service=\"{scenario['service']}\", environment=\"{environment}\", fp=\"{fp}\"}}",
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "aiops-its-webhook",
        "groupLabels": {
            "alertname": alert_name,
            "service": scenario["service"],
            "environment": environment,
        },
        "commonLabels": {
            "alertname": alert_name,
            "service": scenario["service"],
            "environment": environment,
            "severity": scenario["severity"],
            "benchmark_suite": "AIOpsLab",
            "benchmark_app": scenario["app"],
            "benchmark_problem_id": scenario["problem_id"],
            "benchmark_phase": scenario["phase"],
        },
        "commonAnnotations": {
            "summary": f"[AIOpsLab Benchmark] {scenario['name']}: {scenario['description']}",
            "expected_root_cause": scenario["expected_root_cause"],
            "runbook_hint": f"inspect_benchmark_{scenario['fault_type']}",
        },
        "externalURL": "http://alertmanager:9093",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": alert_name,
                    "service": scenario["service"],
                    "environment": environment,
                    "severity": scenario["severity"],
                    "benchmark_suite": "AIOpsLab",
                    "benchmark_app": scenario["app"],
                    "benchmark_problem_id": scenario["problem_id"],
                },
                "annotations": {
                    "summary": f"[AIOpsLab Benchmark] {scenario['name']}: {scenario['description']}",
                    "expected_root_cause": scenario["expected_root_cause"],
                    "runbook_hint": f"inspect_benchmark_{scenario['fault_type']}",
                },
                "startsAt": now_iso,
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "http://prometheus:9090",
                "fingerprint": fp,
            }
        ],
    }

    service = AlertService(session)
    res = await service.ingest_alertmanager_payload(payload)
    return {
        "status": "success",
        "mode": "aiopslab_benchmark",
        "scenario": scenario,
        "message": f"Đã khởi chạy mô phỏng benchmark AIOpsLab '{scenario['name']}'. Hệ thống đang phân tích RCA và gửi cảnh báo.",
        "accepted": res.accepted,
    }


@bff_router.post("/demo/simulate")
async def simulate_incident(
    mode: str = Query("high_error", description="Simulation mode: high_error, high_latency, or instant"),
    duration_seconds: int = Query(35, ge=5, le=120),
    session: AsyncSession = Depends(get_db_session),
):
    if mode == "instant":
        from datetime import datetime, timezone
        import random
        from aiops_its.alerts.service import AlertService

        fp = f"sim-{random.randint(100000, 999999)}"
        now_iso = datetime.now(timezone.utc).isoformat()
        payload = {
            "version": "4",
            "groupKey": f"{{}}:{{alertname=\"HighErrorRate\", service=\"sample-service\", environment=\"development\", fp=\"{fp}\"}}",
            "truncatedAlerts": 0,
            "status": "firing",
            "receiver": "aiops-its-webhook",
            "groupLabels": {
                "alertname": "HighErrorRate",
                "service": "sample-service",
                "environment": "development",
            },
            "commonLabels": {
                "alertname": "HighErrorRate",
                "service": "sample-service",
                "environment": "development",
                "severity": "critical",
            },
            "commonAnnotations": {
                "summary": "Mô phỏng sự cố: Tỉ lệ lỗi trên sample-service tăng đột biến",
                "runbook_hint": "inspect_error_logs",
            },
            "externalURL": "http://alertmanager:9093",
            "alerts": [
                {
                    "status": "firing",
                    "labels": {
                        "alertname": "HighErrorRate",
                        "service": "sample-service",
                        "environment": "development",
                        "severity": "critical",
                    },
                    "annotations": {
                        "summary": "Mô phỏng sự cố: Tỉ lệ lỗi trên sample-service tăng đột biến",
                        "runbook_hint": "inspect_error_logs",
                    },
                    "startsAt": now_iso,
                    "endsAt": "0001-01-01T00:00:00Z",
                    "generatorURL": "http://prometheus:9090",
                    "fingerprint": fp,
                }
            ],
        }
        service = AlertService(session)
        res = await service.ingest_alertmanager_payload(payload)
        return {
            "status": "success",
            "mode": "instant",
            "message": "Đã tạo sự cố mô phỏng tức thì. AI Agent đang phân tích và sẽ gửi Telegram ngay.",
            "accepted": res.accepted,
        }

    service_url = settings.SAMPLE_SERVICE_URL or "http://sample-service:8000"
    asyncio.create_task(_simulate_sample_service_workload(service_url, mode, duration_seconds))
    return {
        "status": "started",
        "mode": mode,
        "duration_seconds": duration_seconds,
        "message": f"Đang kích hoạt sự cố mô phỏng ({mode}) trên sample-service. Prometheus sẽ tự động phát hiện trong 15-20 giây.",
    }
