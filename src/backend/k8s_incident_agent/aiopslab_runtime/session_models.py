"""Durable scenario session receipt and phase models."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
import json
import re
from typing import Any


class SessionPhase(str, Enum):
    CREATED = "CREATED"
    WAITING_FOR_TARGET = "WAITING_FOR_TARGET"
    ACQUIRING_LEASE = "ACQUIRING_LEASE"
    VERIFYING_BASELINE = "VERIFYING_BASELINE"
    STARTING_EXPERIMENT_WORKLOAD = "STARTING_EXPERIMENT_WORKLOAD"
    INJECTING_FAULT = "INJECTING_FAULT"
    FAULT_ACTIVE = "FAULT_ACTIVE"
    OBSERVING = "OBSERVING"
    ALERT_DETECTED = "ALERT_DETECTED"
    RCA_RUNNING = "RCA_RUNNING"
    RECOVERING = "RECOVERING"
    VERIFYING_RECOVERY = "VERIFYING_RECOVERY"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    RECOVERY_FAILED = "RECOVERY_FAILED"
    RECOVERED = "RECOVERED"


TERMINAL_SESSION_PHASES = {
    SessionPhase.COMPLETED.value,
    SessionPhase.RECOVERED.value,
}

_SECRET_KEYS = {
    "token",
    "kubeconfig",
    "password",
    "secret",
    "authorization",
    "api_key",
    "private_key",
}


def redact_secrets(data: Any) -> Any:
    if isinstance(data, dict):
        result = {}
        for key, value in data.items():
            k_lower = str(key).lower()
            if any(s in k_lower for s in _SECRET_KEYS):
                result[key] = "[REDACTED]"
            else:
                result[key] = redact_secrets(value)
        return result
    if isinstance(data, list):
        return [redact_secrets(item) for item in data]
    if isinstance(data, str):
        if any(s in data.lower() for s in ("bearer ", "kind: config", "client-certificate-data")):
            return "[REDACTED]"
    return data


@dataclass(frozen=True)
class SessionReceipt:
    lab_run_id: str
    application_id: str
    namespace: str
    phase: str
    workload_name: str | None
    mutation_attempted: bool
    mutation_confirmed: bool
    recovery_status: str
    lease_expires_at: datetime
    updated_at: datetime
    target_generation: str | None = None
    lease_name: str = "k8s-incident-agent-experiment-lock"
    receipt_name: str | None = None
    resource_version: str | None = None
    failure_code: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        data = {
            "run_id": self.lab_run_id,
            "lab_run_id": self.lab_run_id,
            "application_id": self.application_id,
            "namespace": self.namespace,
            "phase": self.phase,
            "workload_name": self.workload_name,
            "mutation_attempted": self.mutation_attempted,
            "mutation_confirmed": self.mutation_confirmed,
            "recovery_status": self.recovery_status,
            "target_generation": self.target_generation,
            "lease_name": self.lease_name,
            "receipt_name": self.receipt_name or f"k8s-incident-agent-session-{self.lab_run_id}",
            "resource_version": self.resource_version,
            "failure_code": self.failure_code,
            "lease_expires_at": self.lease_expires_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
        return redact_secrets(data)

    def to_configmap_data(self) -> dict[str, str]:
        public = self.to_public_dict()
        return {k: json.dumps(v) if not isinstance(v, str) else v for k, v in public.items() if v is not None}

    @classmethod
    def from_configmap_data(
        cls, data: dict[str, str], resource_version: str | None = None
    ) -> SessionReceipt:
        def _parse_bool(val: Any) -> bool:
            if isinstance(val, bool):
                return val
            return str(val).lower() in ("true", "1")

        def _parse_datetime(val: Any) -> datetime:
            if isinstance(val, datetime):
                return val
            # Strip quotes if json encoded
            cleaned = str(val).strip('"').strip("'")
            return datetime.fromisoformat(cleaned)

        def _parse_nullable_str(val: Any) -> str | None:
            if val is None or val == "null":
                return None
            if isinstance(val, str) and val.startswith('"') and val.endswith('"'):
                try:
                    return json.loads(val)
                except Exception:
                    pass
            return str(val) if val != "" else None

        return cls(
            lab_run_id=data["lab_run_id"].strip('"'),
            application_id=data["application_id"].strip('"'),
            namespace=data["namespace"].strip('"'),
            phase=data["phase"].strip('"'),
            workload_name=_parse_nullable_str(data.get("workload_name")),
            mutation_attempted=_parse_bool(data.get("mutation_attempted", "false")),
            mutation_confirmed=_parse_bool(data.get("mutation_confirmed", "false")),
            recovery_status=data.get("recovery_status", "NOT_REQUIRED").strip('"'),
            lease_expires_at=_parse_datetime(data["lease_expires_at"]),
            updated_at=_parse_datetime(data["updated_at"]),
            target_generation=_parse_nullable_str(data.get("target_generation")),
            lease_name=data.get("lease_name", "k8s-incident-agent-experiment-lock").strip('"'),
            receipt_name=_parse_nullable_str(data.get("receipt_name")),
            resource_version=resource_version,
            failure_code=_parse_nullable_str(data.get("failure_code")),
        )
