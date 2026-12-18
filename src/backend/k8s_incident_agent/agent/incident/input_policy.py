"""Trust boundary for alert-derived investigation inputs."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Mapping

from pydantic import BaseModel, ConfigDict

from k8s_incident_agent.alerts.domain import AlertRecord


_CONTROL_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
_SENSITIVE_KEY = re.compile(
    r"(?:authorization|api[-_]?key|cookie|credential|password|passwd|secret|token)",
    re.IGNORECASE,
)
_INLINE_SECRET = re.compile(
    r"(?i)\b(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*([^\s,;]+)"
)
_BEARER_TOKEN = re.compile(r"(?i)\bbearer\s+[^\s,;]+")
_URL_CREDENTIALS = re.compile(r"(?<=://)[^/@\s:]+:[^/@\s]+@")
_TRUNCATION_MARKER = "... [TRUNCATED]"


class _FrozenInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class InvestigationControlIntent(_FrozenInput):
    alert_name: str
    service: str
    environment: str
    severity: str
    status: str
    signal_family: str | None = None
    log_type: str | None = None
    application: str | None = None
    telemetry_source: str | None = None


class AlertDisplayContext(_FrozenInput):
    alert_id: str
    fingerprint: str
    starts_at: datetime
    labels: dict[str, str]
    annotations: dict[str, str]


class CompiledInvestigationInput(_FrozenInput):
    control_intent: InvestigationControlIntent
    display_context: AlertDisplayContext


class InvestigationInputPolicy:
    """Compile trusted control fields and bounded untrusted display text."""

    CONTROL_LABELS = ("signal_family", "log_type", "application", "telemetry_source")

    def __init__(
        self,
        *,
        max_entries_per_section: int = 32,
        max_value_bytes: int = 512,
        max_total_bytes: int = 4_096,
    ) -> None:
        if min(max_entries_per_section, max_value_bytes, max_total_bytes) <= 0:
            raise ValueError("investigation input limits must be positive")
        self.max_entries_per_section = max_entries_per_section
        self.max_value_bytes = max_value_bytes
        self.max_total_bytes = max_total_bytes

    def compile(self, alert: AlertRecord) -> CompiledInvestigationInput:
        labels = alert.labels or {}
        control_labels = {
            key: self._control_label(labels.get(key)) for key in self.CONTROL_LABELS
        }
        remaining = self.max_total_bytes
        display_labels, used = self._display_mapping(labels, remaining)
        remaining -= used
        display_annotations, _ = self._display_mapping(alert.annotations or {}, remaining)

        return CompiledInvestigationInput(
            control_intent=InvestigationControlIntent(
                alert_name=self._canonical_control(alert.alert_name, "UnknownAlert"),
                service=self._canonical_control(alert.service, "unknown-service"),
                environment=self._canonical_control(alert.environment, "unknown-environment"),
                severity=self._canonical_control(alert.severity, "unknown"),
                status=self._canonical_control(
                    getattr(alert.status, "value", alert.status),
                    "UNKNOWN",
                ),
                **control_labels,
            ),
            display_context=AlertDisplayContext(
                alert_id=self._bounded(str(alert.id), 128),
                fingerprint=self._bounded(str(alert.fingerprint), 256),
                starts_at=alert.starts_at,
                labels=display_labels,
                annotations=display_annotations,
            ),
        )

    @staticmethod
    def _control_label(value: object) -> str | None:
        candidate = str(value or "").strip()
        return candidate if _CONTROL_VALUE.fullmatch(candidate) else None

    @staticmethod
    def _canonical_control(value: object, fallback: str) -> str:
        candidate = str(value or "").strip()
        return candidate if _CONTROL_VALUE.fullmatch(candidate) else fallback

    def _display_mapping(
        self,
        values: Mapping[object, object],
        remaining_bytes: int,
    ) -> tuple[dict[str, str], int]:
        result: dict[str, str] = {}
        used = 0
        sorted_items = sorted(values.items(), key=lambda item: str(item[0]))
        for raw_key, raw_value in sorted_items[: self.max_entries_per_section]:
            key_budget = min(128, max(0, remaining_bytes - used))
            if key_budget <= 0:
                break
            key = self._bounded(str(raw_key), key_budget)
            key_bytes = len(key.encode("utf-8"))
            value = (
                "[REDACTED]"
                if _SENSITIVE_KEY.search(key)
                else self._redact(str(raw_value))
            )
            available = min(
                self.max_value_bytes,
                max(0, remaining_bytes - used - key_bytes),
            )
            if available <= 0:
                break
            bounded_value = self._bounded(value, available)
            result[key] = bounded_value
            used += key_bytes + len(bounded_value.encode("utf-8"))
        return result, used

    @staticmethod
    def _redact(value: str) -> str:
        redacted = _URL_CREDENTIALS.sub("[REDACTED]@", value)
        redacted = _BEARER_TOKEN.sub("Bearer [REDACTED]", redacted)
        return _INLINE_SECRET.sub(lambda match: f"{match.group(1)}=[REDACTED]", redacted)

    @staticmethod
    def _bounded(value: str, limit: int) -> str:
        encoded = value.encode("utf-8")
        if len(encoded) <= limit:
            return value
        marker = _TRUNCATION_MARKER.encode("utf-8")
        if limit <= len(marker):
            return marker[:limit].decode("utf-8", errors="ignore")
        prefix = encoded[: limit - len(marker)].decode("utf-8", errors="ignore")
        return prefix + _TRUNCATION_MARKER
