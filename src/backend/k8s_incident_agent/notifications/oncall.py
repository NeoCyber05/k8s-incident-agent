"""Provider-neutral on-call webhook delivery.

The notification domain stores an ``ONCALL`` attempt independently from the
Telegram attempt.  A small webhook adapter keeps the core flow agnostic to a
specific vendor (PagerDuty, Opsgenie, an internal on-call gateway, etc.).
"""

from dataclasses import dataclass
from typing import Any, Dict, Optional

import httpx

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.rca.domain import RcaReport

logger = get_logger("k8s_incident_agent.notifications.oncall")


@dataclass
class OnCallDeliveryReceipt:
    event_id: Optional[str]
    status: str  # "SENT" | "RETRYING" | "FAILED"
    error: Optional[str] = None


def format_oncall_payload(
    alert: AlertRecord,
    report: RcaReport,
    ui_base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a vendor-neutral incident payload.

    Keep the complete RCA as structured data so the configured on-call
    gateway can render or route it without coupling this service to one
    provider's schema.
    """

    base_url = (ui_base_url or settings.UI_BASE_URL).rstrip("/")
    top_cause = report.root_causes[0] if report.root_causes else None
    return {
        "event_type": "k8s-incident-agent.rca.completed.v1",
        "dedup_key": f"{alert.id}:{report.run_id}",
        "alert": {
            "id": alert.id,
            "name": alert.alert_name,
            "service": alert.service,
            "environment": alert.environment,
            "severity": alert.severity,
            "status": alert.status.value,
            "fingerprint": alert.fingerprint,
        },
        "rca": {
            "run_id": report.run_id,
            "summary": report.summary,
            "root_causes": report.root_causes,
            "top_cause": top_cause,
            "suggested_actions": report.suggested_actions,
            "missing_data": report.missing_data,
            "overall_confidence": report.overall_confidence,
            "schema_version": report.schema_version,
        },
        "links": {"details": f"{base_url}/alerts/{alert.id}"},
    }


class OnCallClient:
    """Send incident payloads to a configured on-call gateway webhook."""

    def __init__(
        self,
        webhook_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ):
        self.webhook_url = webhook_url if webhook_url is not None else settings.ONCALL_WEBHOOK_URL
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.ONCALL_TIMEOUT_SECONDS
        )

    async def send_incident(
        self,
        alert: AlertRecord,
        report: RcaReport,
    ) -> OnCallDeliveryReceipt:
        if not self.webhook_url:
            return OnCallDeliveryReceipt(
                event_id=None,
                status="FAILED",
                error="ONCALL_WEBHOOK_URL is not configured",
            )

        payload = format_oncall_payload(alert, report)
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(self.webhook_url, json=payload)

            if 200 <= response.status_code < 300:
                # Gateways may return an event id in JSON, but accepting an
                # empty/non-JSON body keeps the adapter broadly compatible.
                event_id = None
                try:
                    body = response.json()
                    event_id = body.get("event_id") or body.get("id")
                except ValueError:
                    pass
                return OnCallDeliveryReceipt(
                    event_id=str(event_id) if event_id is not None else "accepted",
                    status="SENT",
                )

            if response.status_code == 429 or response.status_code >= 500:
                return OnCallDeliveryReceipt(
                    event_id=None,
                    status="RETRYING",
                    error=f"On-call gateway unavailable ({response.status_code})",
                )

            return OnCallDeliveryReceipt(
                event_id=None,
                status="FAILED",
                error=f"On-call gateway rejected request ({response.status_code}): {response.text[:100]}",
            )
        except Exception as ex:
            logger.error(f"On-call network error: {ex}")
            return OnCallDeliveryReceipt(
                event_id=None,
                status="RETRYING",
                error=f"Network error: {str(ex)}",
            )
