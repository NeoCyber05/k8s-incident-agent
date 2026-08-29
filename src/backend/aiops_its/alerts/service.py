from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from typing import Any, Dict, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy.exc import IntegrityError, OperationalError

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.alerts.schemas import WebhookIngestionResponse
from aiops_its.platform_kernel.observability import get_logger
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


def normalize_alertmanager_item(item: Dict[str, Any]) -> NormalizedAlertItem:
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

    # Allow-listed annotations
    filtered_annotations = {
        k: str(v) for k, v in annotations.items()
        if k in ("summary", "description", "runbook_hint", "dashboard_url")
    }

    # Clean labels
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
    )


class AlertService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.repo = AlertRepository(session)
        self.rca_repo = RcaRepository(session)

    async def ingest_alertmanager_payload(self, payload: Dict[str, Any]) -> WebhookIngestionResponse:
        for retry in range(3):
            try:
                return await self._ingest_alertmanager_payload(payload)
            except IntegrityError:
                await self.session.rollback()
                if retry == 2:
                    raise
            except OperationalError as ex:
                if not _is_retryable_transaction_error(ex):
                    raise
                await self.session.rollback()
                if retry == 2:
                    raise

        raise RuntimeError("Alert ingestion retry loop exhausted")

    async def _ingest_alertmanager_payload(self, payload: Dict[str, Any]) -> WebhookIngestionResponse:
        alerts_list = payload.get("alerts", [])
        if not alerts_list and "labels" in payload:
            alerts_list = [payload]

        accepted = 0
        duplicate = 0
        resolved = 0
        rejected = 0

        normalized_items: List[NormalizedAlertItem] = []
        for raw_item in alerts_list:
            try:
                norm = normalize_alertmanager_item(raw_item)
            except Exception as ex:
                logger.warning(f"Failed to normalize alert item: {ex}")
                rejected += 1
                continue
            normalized_items.append(norm)

        # Every transaction acquires existing-alert locks in one global order.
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
                        resolved += 1

                    else:
                        duplicate += 1
                else:
                    # Received resolved for non-existing alert
                    duplicate += 1
            else:
                # Firing status
                if existing_alert:
                    transition = existing_alert.apply_firing(starts_at=norm.starts_at)
                    if transition.changed:
                        await self.repo.save(existing_alert)
                        accepted += 1
                        if transition.should_start_rca:
                            next_version = await self.rca_repo.get_next_analysis_version(existing_alert.id)
                            await self.rca_repo.save_run(
                                RcaRun.create(
                                    alert_id=existing_alert.id,
                                    analysis_version=next_version,
                                )
                            )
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
                    new_run = RcaRun.create(alert_id=new_alert.id, analysis_version=1)
                    await self.repo.save(new_alert)
                    await self.rca_repo.save_run(new_run)
                    accepted += 1

        # Alert and its queued run are committed together. No outbox row is
        # written by the active ingestion path.
        await self.session.commit()

        return WebhookIngestionResponse(
            accepted=accepted,
            duplicate=duplicate,
            resolved=resolved,
            rejected=rejected,
        )
