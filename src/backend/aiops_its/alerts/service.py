from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from typing import Any, Dict, List, Optional, Set
import uuid

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from aiops_its.platform_kernel.mongo import commit_unit, rollback_unit
IntegrityError = OperationalError = Exception
AsyncSession = Any
select = None

from aiops_its.alerts.documents import _ensure_utc
from aiops_its.alerts.domain import AlertRecord, AlertStatus
from aiops_its.alerts.repository import AlertRepository
from aiops_its.alerts.schemas import WebhookIngestionResponse
from aiops_its.chat_sessions.correlation import CorrelationInput, IncidentCorrelationPolicy
from aiops_its.chat_sessions.domain import IncidentStatus
from aiops_its.chat_sessions.repository import IncidentRepository
from aiops_its.notifications.documents import notification_attempt_to_document
from aiops_its.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
)
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.live_events import publish_live_event
from aiops_its.platform_kernel.mongo_transactions import run_transaction
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.platform_kernel.work_wake import WorkKind, publish_work_wakeup
from aiops_its.rca.domain import RcaRun
from aiops_its.rca.repository import RcaRepository

logger = get_logger("aiops_its.alerts.service")


def _is_retryable_transaction_error(error: OperationalError) -> bool:
    original = getattr(error, "orig", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if sqlstate in {"40001", "40P01"}:
        return True

    message = str(error).lower()
    return "deadlock" in message or "serialization" in message or "database is locked" in message


@dataclass
class NormalizedAlertItem:
    fingerprint: str
    alert_name: str
    service: str
    environment: str
    severity: str
    status: str
    starts_at: datetime
    ends_at: Optional[datetime]
    labels: Dict[str, str]
    annotations: Dict[str, str]
    alertmanager_group_key: Optional[str] = None


def parse_rfc3339_timestamp(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str or ts_str.startswith("0001-01-01"):
        return None
    try:
        # Replace trailing 'Z' with UTC offset
        clean_ts = ts_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def generate_fingerprint_fallback(alert_name: str, service: str, environment: str, starts_at_str: str) -> str:
    seed = f"{alert_name}:{service}:{environment}:{starts_at_str}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def normalize_alertmanager_item(item: Dict[str, Any], group_key: Optional[str] = None) -> NormalizedAlertItem:
    labels = item.get("labels", {})
    annotations = item.get("annotations", {})
    status_str = item.get("status", "firing").lower()

    alert_name = labels.get("alertname", "UnknownAlert")
    service = labels.get("service", "unknown-service")
    environment = labels.get("environment", "development")
    severity = labels.get("severity", "warning")

    starts_at_str = item.get("startsAt")
    ends_at_str = item.get("endsAt")

    starts_at = parse_rfc3339_timestamp(starts_at_str) or datetime.now(timezone.utc)
    ends_at = parse_rfc3339_timestamp(ends_at_str)

    fingerprint = item.get("fingerprint")
    if not fingerprint:
        fingerprint = generate_fingerprint_fallback(alert_name, service, environment, starts_at_str or "")

    filtered_annotations = {
        k: str(v) for k, v in annotations.items()
        if k in ("summary", "description", "runbook_hint", "dashboard_url")
    }
    if "detection_evaluated_at" in annotations and "detection_schema_version" in annotations:
        from aiops_its.detection.smart.evidence import SUPPORTED_SCHEMA_VERSION, parse_bounded_evidence_epoch

        evaluated_at = parse_bounded_evidence_epoch(annotations.get("detection_evaluated_at"))
        schema_version = annotations.get("detection_schema_version")
        if evaluated_at is not None and schema_version == SUPPORTED_SCHEMA_VERSION:
            filtered_annotations["detection_evaluated_at"] = str(annotations["detection_evaluated_at"])
            filtered_annotations["detection_schema_version"] = str(schema_version)
        else:
            logger.warning(
                "Dropping smart-alerting evidence annotations for alert "
                f"{alert_name!r}: detection_evaluated_at={annotations.get('detection_evaluated_at')!r} "
                f"detection_schema_version={schema_version!r} failed validation."
            )

    filtered_labels = {k: str(v) for k, v in labels.items() if not k.startswith("__")}

    return NormalizedAlertItem(
        fingerprint=fingerprint,
        alert_name=alert_name,
        service=service,
        environment=environment,
        severity=severity,
        status=status_str,
        starts_at=starts_at,
        ends_at=ends_at,
        labels=filtered_labels,
        annotations=filtered_annotations,
        alertmanager_group_key=group_key,
    )


class AlertService:
    def __init__(self, session: AsyncSession | AsyncDatabase):
        if isinstance(session, AsyncDatabase):
            self.db = session
            self.session = None
            self.repo = AlertRepository(session)
            self.incident_repo = IncidentRepository(session)
            self.rca_repo = None
            self.notification_repo = None
        else:
            self.db = None
            self.session = session
            self.repo = AlertRepository(session)
            self.rca_repo = RcaRepository(session)
            self.notification_repo = NotificationRepository(session)
            self.incident_repo = IncidentRepository(session)

        self.incident_policy = IncidentCorrelationPolicy(
            use_alertmanager_group_key=settings.INCIDENT_USE_ALERTMANAGER_GROUP_KEY
        )
        self._its_coordinator = None

    def _its(self):
        """Topology-aware ITS coordinator, only when the module is enabled."""
        if not settings.ITS_MODULE_ENABLED:
            return None
        if self._its_coordinator is None:
            from aiops_its.its.incidents import ItsIncidentCoordinator

            target = self.db if self.db is not None else self.session
            self._its_coordinator = ItsIncidentCoordinator(target)
        return self._its_coordinator

    def _correlate(self, alert: AlertRecord, group_key: Optional[str]) -> tuple[str, str]:
        """Return (correlation_key, incident_title) for an alert."""
        coordinator = self._its()
        context = coordinator.context_for(alert.labels) if coordinator is not None else None
        correlation_key = self.incident_policy.key_for(
            CorrelationInput(
                fingerprint=alert.fingerprint,
                target_id=alert.labels.get("application_id") or alert.service,
                labels=alert.labels,
                alertmanager_group_key=group_key,
                topology_scope=context.scope if context is not None else None,
            )
        )
        title = f"{alert.service} · {alert.alert_name}"
        if context is not None:
            site = coordinator.topology.node(context.site_id)
            title = f"{site.display_name or site.id} · {title}"
        return correlation_key, title

    async def _reconcile_its(
        self,
        alert: AlertRecord,
        incident_id: Optional[str],
        wake_kinds: Set[WorkKind],
        *,
        rca_already_started: bool = False,
    ):
        coordinator = self._its()
        if coordinator is None or incident_id is None or coordinator.context_for(alert.labels) is None:
            return None
        result = await coordinator.reconcile(incident_id, alert.last_seen_at)
        for promoted_id in result.promoted:
            if rca_already_started and promoted_id == alert.id:
                continue
            await self._start_promoted_rca(promoted_id, wake_kinds)
        return result

    async def _start_promoted_rca(self, alert_id: str, wake_kinds: Set[WorkKind]) -> None:
        alert = await self.repo.get_by_id(alert_id)
        if alert is None or alert.status != AlertStatus.FIRING:
            return
        next_version = await self.rca_repo.get_next_analysis_version(alert.id)
        run = RcaRun.create(alert_id=alert.id, analysis_version=next_version)
        await self.rca_repo.save_run(run)
        wake_kinds.add(WorkKind.RCA)
        await self._enqueue_notification(
            alert=alert,
            run_id=run.id,
            phase=NotificationPhase.INITIAL,
            wake_kinds=wake_kinds,
        )

    async def ingest_alertmanager_payload(self, payload: Dict[str, Any]) -> WebhookIngestionResponse:
        if self.db is not None:
            return await run_transaction(self.db, lambda s: self._ingest_mongo(payload, s))

        for retry in range(3):
            try:
                return await self._ingest_alertmanager_payload(payload)
            except IntegrityError:
                await rollback_unit(self.session)
                if retry == 2:
                    raise
            except OperationalError as ex:
                if not _is_retryable_transaction_error(ex):
                    raise
                await rollback_unit(self.session)
                if retry == 2:
                    raise

        raise RuntimeError("Alert ingestion retry loop exhausted")

    # --------------------------------------------------------------------------
    # MongoDB Transaction Implementation
    # --------------------------------------------------------------------------

    async def _ingest_mongo(
        self, payload: Dict[str, Any], session: AsyncClientSession
    ) -> WebhookIngestionResponse:
        alerts_list = payload.get("alerts", [])
        if not alerts_list and "labels" in payload:
            alerts_list = [payload]

        top_level_group_key = payload.get("groupKey")
        accepted = 0
        duplicate = 0
        resolved = 0
        rejected = 0

        normalized_items: List[NormalizedAlertItem] = []
        for raw_item in alerts_list:
            try:
                norm = normalize_alertmanager_item(raw_item, group_key=top_level_group_key)
            except Exception as ex:
                logger.warning(f"Failed to normalize alert item: {ex}")
                rejected += 1
                continue
            normalized_items.append(norm)

        for norm in sorted(normalized_items, key=lambda item: item.fingerprint):
            existing_alert = await self.repo.get_by_fingerprint(
                norm.fingerprint,
                session=session,
            )

            if norm.status == "resolved":
                if existing_alert:
                    ends_at = norm.ends_at or datetime.now(timezone.utc)
                    transition = existing_alert.apply_resolved(ends_at=ends_at)
                    if transition.changed:
                        await self.repo.save(existing_alert, session=session)
                        incident = await self.incident_repo.mark_alert_resolved(
                            existing_alert.id, ends_at, settings.INCIDENT_CLOSE_GRACE_SECONDS, session=session
                        )
                        if incident is not None:
                            await self._reconcile_its_mongo(existing_alert, incident.id, session=session)
                        resolved += 1
                        if transition.should_enqueue_resolved:
                            latest_run = await self.db.rca_runs.find_one(
                                {"alert_id": existing_alert.id},
                                sort=[("analysis_version", -1)],
                                session=session,
                            )
                            if latest_run is not None:
                                await self._enqueue_notification_mongo(
                                    alert=existing_alert,
                                    run_id=latest_run["_id"],
                                    phase=NotificationPhase.RESOLVED,
                                    session=session,
                                )
                    else:
                        duplicate += 1
                else:
                    duplicate += 1
            else:
                # Firing status
                if existing_alert:
                    await self.incident_repo.reopen_for_alert(existing_alert.id, norm.starts_at, session=session)
                    transition = existing_alert.apply_firing(
                        starts_at=norm.starts_at,
                        severity=norm.severity,
                        service=norm.service,
                        environment=norm.environment,
                        labels=norm.labels,
                        annotations=norm.annotations,
                        alert_name=norm.alert_name,
                    )
                    await self.repo.save(existing_alert, session=session)

                    correlation_key, title = self._correlate(existing_alert, norm.alertmanager_group_key)
                    attachment = await self.incident_repo.attach_alert(
                        alert=existing_alert,
                        correlation_key=correlation_key,
                        title=title,
                        now=existing_alert.last_seen_at,
                        session=session,
                    )
                    its_result = await self._reconcile_its_mongo(
                        existing_alert,
                        attachment.incident.id,
                        rca_already_started=transition.should_start_rca,
                        session=session,
                    )

                    if transition.should_start_rca and await self._held_by_manual_lab_run_mongo(
                        existing_alert.labels, session=session
                    ):
                        accepted += 1
                    elif transition.should_start_rca and its_result is not None and its_result.is_symptom(
                        existing_alert.id
                    ):
                        accepted += 1
                    elif transition.should_start_rca:
                        latest_run = await self.db.rca_runs.find_one(
                            {"alert_id": existing_alert.id},
                            sort=[("analysis_version", -1)],
                            session=session,
                        )
                        next_version = (latest_run["analysis_version"] + 1) if latest_run else 1
                        run_id = await self._enqueue_rca_mongo(existing_alert, next_version, session=session)
                        if transition.should_enqueue_initial:
                            await self._enqueue_notification_mongo(
                                alert=existing_alert,
                                run_id=run_id,
                                phase=NotificationPhase.INITIAL,
                                session=session,
                            )
                        accepted += 1
                    elif transition.content_changed:
                        duplicate += 1
                    else:
                        duplicate += 1
                else:
                    new_alert = AlertRecord.raise_alert(
                        fingerprint=norm.fingerprint,
                        alert_name=norm.alert_name,
                        service=norm.service,
                        environment=norm.environment,
                        severity=norm.severity,
                        starts_at=norm.starts_at,
                        labels=norm.labels,
                        annotations=norm.annotations,
                    )
                    await self.repo.save(new_alert, session=session)

                    correlation_key, title = self._correlate(new_alert, norm.alertmanager_group_key)
                    attachment = await self.incident_repo.attach_alert(
                        alert=new_alert,
                        correlation_key=correlation_key,
                        title=title,
                        now=new_alert.last_seen_at,
                        session=session,
                    )
                    its_result = await self._reconcile_its_mongo(new_alert, attachment.incident.id, session=session)
                    is_its_symptom = its_result is not None and its_result.is_symptom(new_alert.id)

                    if not is_its_symptom and not await self._held_by_manual_lab_run_mongo(new_alert.labels, session=session):
                        run_id = await self._enqueue_rca_mongo(new_alert, 1, session=session)
                        await self._enqueue_notification_mongo(
                            alert=new_alert,
                            run_id=run_id,
                            phase=NotificationPhase.INITIAL,
                            session=session,
                        )
                    accepted += 1

        return WebhookIngestionResponse(
            accepted=accepted,
            duplicate=duplicate,
            resolved=resolved,
            rejected=rejected,
        )

    async def _enqueue_rca_mongo(self, alert: AlertRecord, version: int, session: AsyncClientSession) -> str:
        run_id = str(uuid.uuid4())
        now = _ensure_utc(alert.last_seen_at) or datetime.now(timezone.utc)
        doc = {
            "_id": run_id,
            "alert_id": alert.id,
            "analysis_version": int(version),
            "state": "QUEUED",
            "provider": None,
            "model": None,
            "llm_execution": None,
            "started_at": now,
            "claimed_at": None,
            "completed_at": None,
            "error_code": None,
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
            "available_at": now,
            "attempt": 0,
            "last_error": None,
            "report": None,
            "updated_at": now,
        }
        await self.db.rca_runs.insert_one(doc, session=session)
        await publish_live_event(
            self.db,
            session,
            "rca.updated",
            {"run_id": run_id, "alert_id": alert.id, "state": "QUEUED"},
        )
        return run_id

    async def _enqueue_notification_mongo(
        self,
        *,
        alert: AlertRecord,
        run_id: str,
        phase: NotificationPhase,
        session: AsyncClientSession,
    ) -> None:
        now = _ensure_utc(alert.last_seen_at) or datetime.now(timezone.utc)
        channels = [NotificationChannel.TELEGRAM]
        if settings.ONCALL_ENABLED:
            channels.append(NotificationChannel.ONCALL)
        open_states = [NotificationState.PENDING.value, NotificationState.RETRYING.value]
        for channel in channels:
            if phase == NotificationPhase.RESOLVED:
                # A recovery message makes any not-yet-delivered firing message obsolete.
                await self.db.notification_attempts.update_many(
                    {"run_id": run_id, "channel": channel.value, "state": {"$in": open_states}},
                    {"$set": {"state": NotificationState.SUPERSEDED.value, "updated_at": now}},
                    session=session,
                )
            attempt = NotificationAttempt(
                id=str(uuid.uuid4()),
                channel=channel,
                alert_id=alert.id,
                run_id=run_id,
                dedup_key=f"{run_id}:{channel.value}:{phase.value}",
                state=NotificationState.PENDING,
                attempt=0,
                created_at=now,
                updated_at=now,
                phase=phase,
                source_revision=int(alert.version),
                available_at=now,
            )
            await self.db.notification_attempts.insert_one(
                notification_attempt_to_document(attempt), session=session
            )

    async def _held_by_manual_lab_run_mongo(self, labels: Dict[str, Any], session: AsyncClientSession) -> bool:
        application = labels.get("application")
        namespace = labels.get("namespace")
        if not application or not namespace:
            return False
        from aiops_its.lab.repository import ACTIVE_STATES as ACTIVE_LAB_RUN_STATES

        run_doc = await self.db.lab_runs.find_one(
            {
                "manual_investigation": True,
                "application_id": application,
                "namespace": namespace,
                "state": {"$in": list(ACTIVE_LAB_RUN_STATES)},
            },
            session=session,
        )
        return run_doc is not None

    async def _reconcile_its_mongo(
        self,
        alert: AlertRecord,
        incident_id: Optional[str],
        *,
        rca_already_started: bool = False,
        session: AsyncClientSession,
    ):
        coordinator = self._its()
        if coordinator is None or incident_id is None or coordinator.context_for(alert.labels) is None:
            return None
        result = await coordinator.reconcile(incident_id, alert.last_seen_at, mongo_session=session)
        for promoted_id in result.promoted:
            if rca_already_started and promoted_id == alert.id:
                continue
            await self._start_promoted_rca_mongo(promoted_id, session=session)
        return result

    async def _start_promoted_rca_mongo(self, alert_id: str, session: AsyncClientSession) -> None:
        alert = await self.repo.get_by_id(alert_id, session=session)
        if alert is None or alert.status != AlertStatus.FIRING:
            return
        latest_run = await self.db.rca_runs.find_one(
            {"alert_id": alert.id},
            sort=[("analysis_version", -1)],
            session=session,
        )
        next_version = (latest_run["analysis_version"] + 1) if latest_run else 1
        run_id = await self._enqueue_rca_mongo(alert, next_version, session=session)
        await self._enqueue_notification_mongo(
            alert=alert,
            run_id=run_id,
            phase=NotificationPhase.INITIAL,
            session=session,
        )

    # --------------------------------------------------------------------------
    # SQL Implementation (Legacy)
    # --------------------------------------------------------------------------

    async def _enqueue_notification(
        self,
        *,
        alert: AlertRecord,
        run_id: str,
        phase: NotificationPhase,
        wake_kinds: Set[WorkKind],
    ) -> None:
        if phase == NotificationPhase.RESOLVED:
            await self.notification_repo.supersede_pending_attempts(
                run_id=run_id,
                channel=NotificationChannel.TELEGRAM,
                before_phase=NotificationPhase.RESOLVED,
            )
            if settings.ONCALL_ENABLED:
                await self.notification_repo.supersede_pending_attempts(
                    run_id=run_id,
                    channel=NotificationChannel.ONCALL,
                    before_phase=NotificationPhase.RESOLVED,
                )

        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert.id,
            run_id=run_id,
            phase=phase,
            source_revision=alert.version,
        )
        await self.notification_repo.save(attempt)
        wake_kinds.add(WorkKind.NOTIFICATION)

        if settings.ONCALL_ENABLED:
            oncall_attempt = NotificationAttempt.create(
                channel=NotificationChannel.ONCALL,
                alert_id=alert.id,
                run_id=run_id,
                phase=phase,
                source_revision=alert.version,
            )
            await self.notification_repo.save(oncall_attempt)

    async def _held_by_manual_lab_run(self, labels: Dict[str, Any]) -> bool:
        from aiops_its.lab.models import LabRunModel
        from aiops_its.lab.repository import ACTIVE_STATES as ACTIVE_LAB_RUN_STATES

        application = labels.get("application")
        namespace = labels.get("namespace")
        if not application or not namespace:
            return False
        run_id = await self.session.scalar(
            select(LabRunModel.id)
            .where(
                LabRunModel.manual_investigation.is_(True),
                LabRunModel.application_id == application,
                LabRunModel.namespace == namespace,
                LabRunModel.state.in_(ACTIVE_LAB_RUN_STATES),
            )
            .limit(1)
        )
        return run_id is not None

    async def _ingest_alertmanager_payload(self, payload: Dict[str, Any]) -> WebhookIngestionResponse:
        alerts_list = payload.get("alerts", [])
        if not alerts_list and "labels" in payload:
            alerts_list = [payload]

        top_level_group_key = payload.get("groupKey")

        accepted = 0
        duplicate = 0
        resolved = 0
        rejected = 0
        wake_kinds: Set[WorkKind] = set()

        normalized_items: List[NormalizedAlertItem] = []
        for raw_item in alerts_list:
            try:
                norm = normalize_alertmanager_item(raw_item, group_key=top_level_group_key)
            except Exception as ex:
                logger.warning(f"Failed to normalize alert item: {ex}")
                rejected += 1
                continue
            normalized_items.append(norm)

        for norm in sorted(normalized_items, key=lambda item: item.fingerprint):
            existing_alert = await self.repo.get_by_fingerprint(
                norm.fingerprint,
                for_update=True,
            )

            if norm.status == "resolved":
                if existing_alert:
                    ends_at = norm.ends_at or datetime.now(timezone.utc)
                    transition = existing_alert.apply_resolved(ends_at=ends_at)
                    if transition.changed:
                        await self.repo.save(existing_alert)
                        incident = await self.incident_repo.mark_alert_resolved(
                            existing_alert.id, ends_at, settings.INCIDENT_CLOSE_GRACE_SECONDS
                        )
                        if incident is not None and incident.status == IncidentStatus.RECOVERY_PENDING:
                            wake_kinds.add(WorkKind.CHAT_SESSION)
                        if incident is not None:
                            await self._reconcile_its(existing_alert, incident.id, wake_kinds)
                        resolved += 1
                        if transition.should_enqueue_resolved:
                            latest_run = await self.rca_repo.get_latest_run_for_alert(
                                existing_alert.id
                            )
                            if latest_run is not None:
                                await self._enqueue_notification(
                                    alert=existing_alert,
                                    run_id=latest_run.id,
                                    phase=NotificationPhase.RESOLVED,
                                    wake_kinds=wake_kinds,
                                )
                    else:
                        duplicate += 1
                else:
                    duplicate += 1
            else:
                if existing_alert:
                    reopened_inc = await self.incident_repo.reopen_for_alert(existing_alert.id, norm.starts_at)
                    if reopened_inc is not None:
                        wake_kinds.add(WorkKind.CHAT_SESSION)

                    transition = existing_alert.apply_firing(
                        starts_at=norm.starts_at,
                        severity=norm.severity,
                        service=norm.service,
                        environment=norm.environment,
                        labels=norm.labels,
                        annotations=norm.annotations,
                        alert_name=norm.alert_name,
                    )
                    await self.repo.save(existing_alert)

                    correlation_key, title = self._correlate(existing_alert, norm.alertmanager_group_key)
                    attachment = await self.incident_repo.attach_alert(
                        alert=existing_alert,
                        correlation_key=correlation_key,
                        title=title,
                        now=existing_alert.last_seen_at,
                    )
                    if attachment.created:
                        wake_kinds.add(WorkKind.CHAT_SESSION)
                    its_result = await self._reconcile_its(
                        existing_alert,
                        attachment.incident.id,
                        wake_kinds,
                        rca_already_started=transition.should_start_rca,
                    )

                    if transition.should_start_rca and await self._held_by_manual_lab_run(
                        existing_alert.labels
                    ):
                        accepted += 1
                    elif transition.should_start_rca and its_result is not None and its_result.is_symptom(
                        existing_alert.id
                    ):
                        accepted += 1
                    elif transition.should_start_rca:
                        next_version = await self.rca_repo.get_next_analysis_version(
                            existing_alert.id
                        )
                        new_run = RcaRun.create(
                            alert_id=existing_alert.id,
                            analysis_version=next_version,
                        )
                        await self.rca_repo.save_run(new_run)
                        wake_kinds.add(WorkKind.RCA)
                        if transition.should_enqueue_initial:
                            await self._enqueue_notification(
                                alert=existing_alert,
                                run_id=new_run.id,
                                phase=NotificationPhase.INITIAL,
                                wake_kinds=wake_kinds,
                            )
                        accepted += 1
                    elif transition.content_changed:
                        duplicate += 1
                    else:
                        duplicate += 1
                else:
                    new_alert = AlertRecord.raise_alert(
                        fingerprint=norm.fingerprint,
                        alert_name=norm.alert_name,
                        service=norm.service,
                        environment=norm.environment,
                        severity=norm.severity,
                        starts_at=norm.starts_at,
                        labels=norm.labels,
                        annotations=norm.annotations,
                    )
                    await self.repo.save(new_alert)

                    correlation_key, title = self._correlate(new_alert, norm.alertmanager_group_key)
                    attachment = await self.incident_repo.attach_alert(
                        alert=new_alert,
                        correlation_key=correlation_key,
                        title=title,
                        now=new_alert.last_seen_at,
                    )
                    if attachment.created:
                        wake_kinds.add(WorkKind.CHAT_SESSION)
                    its_result = await self._reconcile_its(new_alert, attachment.incident.id, wake_kinds)
                    is_its_symptom = its_result is not None and its_result.is_symptom(new_alert.id)

                    if not is_its_symptom and not await self._held_by_manual_lab_run(new_alert.labels):
                        new_run = RcaRun.create(alert_id=new_alert.id, analysis_version=1)
                        await self.rca_repo.save_run(new_run)
                        await self._enqueue_notification(
                            alert=new_alert,
                            run_id=new_run.id,
                            phase=NotificationPhase.INITIAL,
                            wake_kinds=wake_kinds,
                        )
                        wake_kinds.add(WorkKind.RCA)
                    accepted += 1

        if wake_kinds:
            await publish_work_wakeup(self.session, *sorted(wake_kinds, key=lambda k: k.value))

        await commit_unit(self.session)

        return WebhookIngestionResponse(
            accepted=accepted,
            duplicate=duplicate,
            resolved=resolved,
            rejected=rejected,
        )
