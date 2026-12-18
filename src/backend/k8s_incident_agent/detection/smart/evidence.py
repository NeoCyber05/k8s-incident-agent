"""Bridge committed smart-alerting decisions into RCA evidence (Task 9).

This module is the read-only consumer side of Task 7's
``SmartMonitorRepository``: a firing Prometheus alert for a smart monitor
carries only *labels* (stable identity) plus two narrowly-scoped
annotations (``detection_evaluated_at``, ``detection_schema_version``) --
never a database row id, a PromQL fragment, or a URL. ``EvidenceRef.
from_alert`` reconstructs the monitor identity strictly from the alert's own
labels (the same ``source_id``/``segment``/``environment``/``application_id``/
``monitor_id``/``entity_id`` the exporter publishes in ``exporter.py``), so
there is no channel through which an attacker-controlled annotation value
could point this adapter at a different entity than the one the alert is
actually about -- the annotations are bounded data (a timestamp, a schema
version string), never instructions, and never used to build a query or a
fetch target.

``SmartEvidenceAdapter.collect`` then resolves the *latest retained*
snapshot for that identity via ``SmartMonitorRepository.resolve_snapshot``
(Task 7's "retained reference persists between periodic snapshots"
guarantee) and cross-checks the resolved snapshot's own embedded identity
against the alert's labels again before returning anything -- a defense in
depth against a corrupted/stale repository row, on top of the structural
guarantee above. If the snapshot can't be found, or embeds a different
identity, this reports "missing evidence" / "entity_mismatch" explicitly;
it never fabricates a plausible-looking band/ETA/peer summary.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Protocol

__all__ = [
    "SUPPORTED_SCHEMA_VERSION",
    "MAX_EVIDENCE_AGE_SECONDS",
    "CLOCK_SKEW_TOLERANCE_SECONDS",
    "EvidenceRef",
    "SmartEvidenceAdapter",
    "parse_bounded_evidence_epoch",
]

#: The only ``detection_schema_version`` annotation value this adapter will
#: currently accept. A new schema version must be added here explicitly --
#: never accepted implicitly/loosely ("close enough" version matching would
#: let a future, incompatible annotation shape silently pass through).
SUPPORTED_SCHEMA_VERSION = "1"

#: A ``detection_evaluated_at`` older than this is treated as garbage, not a
#: genuine (if slow) evidence pointer -- bounds how far back a worker outage
#: or clock problem can make this adapter look.
MAX_EVIDENCE_AGE_SECONDS = 7 * 24 * 3600.0

#: Small allowance for clock skew between the worker process that stamped
#: the annotation and whatever evaluates "now" here; anything beyond this is
#: rejected as a future timestamp (never a valid evaluation time).
CLOCK_SKEW_TOLERANCE_SECONDS = 60.0

_IDENTITY_LABELS = ("source_id", "segment", "environment", "application_id", "monitor_id", "entity_id")


def parse_bounded_evidence_epoch(raw: Any, *, now: Optional[float] = None) -> Optional[float]:
    """Validate a bounded, finite, recent-past epoch-seconds annotation value.

    Returns ``None`` (never raises, never clamps/coerces) for anything that
    is not a finite number, is in the future beyond clock-skew tolerance, or
    is older than ``MAX_EVIDENCE_AGE_SECONDS`` -- all three are rejected the
    same way a malformed/unknown-schema-version annotation is: explicitly,
    not silently accepted.
    """

    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    current = now if now is not None else time.time()
    if value > current + CLOCK_SKEW_TOLERANCE_SECONDS:
        return None
    if value < current - MAX_EVIDENCE_AGE_SECONDS:
        return None
    return value


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """A stable identity pointer built only from an alert's own labels.

    Distinct from ``k8s_incident_agent.detection.smart.repository.EvidenceRef`` (a
    database-row pointer: ``state_id``/``sequence``) -- this is the
    Prometheus-side pointer: the six-column ``MonitorIdentity`` key plus the
    worker's self-reported evaluation timestamp/schema version. Resolving it
    into an actual snapshot is ``SmartEvidenceAdapter.collect``'s job, via
    the repository.
    """

    source_id: str
    segment: str
    environment: str
    application_id: str
    monitor_id: str
    entity_id: str
    evaluated_at: float
    schema_version: str

    @classmethod
    def from_alert(cls, alert: Any) -> Optional["EvidenceRef"]:
        """Build a ref strictly from ``alert.labels``/``alert.annotations``.

        Returns ``None`` -- never a best-effort partial ref -- when: this is
        not a smart-detector alert (``detector`` label isn't ``smart``), any
        identity label is missing/empty, the ``detection_evaluated_at``
        annotation isn't a finite, in-range epoch, or
        ``detection_schema_version`` isn't exactly the one currently
        supported version string.
        """

        labels: Mapping[str, Any] = getattr(alert, "labels", None) or {}
        annotations: Mapping[str, Any] = getattr(alert, "annotations", None) or {}

        if str(labels.get("detector", "")).strip().lower() != "smart":
            return None

        identity_values: dict[str, str] = {}
        for name in _IDENTITY_LABELS:
            value = labels.get(name)
            if not isinstance(value, str) or not value.strip():
                return None
            identity_values[name] = value

        evaluated_at = parse_bounded_evidence_epoch(annotations.get("detection_evaluated_at"))
        if evaluated_at is None:
            return None

        schema_version = annotations.get("detection_schema_version")
        if schema_version != SUPPORTED_SCHEMA_VERSION:
            return None

        return cls(**identity_values, evaluated_at=evaluated_at, schema_version=schema_version)


class _RepositoryProtocol(Protocol):
    async def latest_evidence_ref_for_identity(self, identity: Any) -> Any: ...

    async def resolve_snapshot(self, ref: Any) -> Any: ...


class SmartEvidenceAdapter:
    """Source-bound RCA evidence adapter for smart-alerting monitors.

    Plugged into ``k8s_incident_agent.rca.evidence.EvidenceCollector.collect`` the
    same way ``ItsTopologyEvidenceProvider`` is: gated on the alert actually
    being a smart-monitor alert, and returning an explicit "unavailable"
    result rather than raising when the database has nothing to offer.
    """

    def __init__(self, session: Any) -> None:
        from k8s_incident_agent.detection.smart.repository import SmartMonitorRepository

        self._repository: _RepositoryProtocol = SmartMonitorRepository(session)

    async def collect(self, alert: Any, window: Mapping[str, Any]) -> dict[str, Any]:
        from k8s_incident_agent.detection.smart.repository import MonitorIdentity

        ref = EvidenceRef.from_alert(alert)
        if ref is None:
            return {
                "available": False,
                "reason": "not_a_smart_alert_or_invalid_detection_annotations",
            }

        identity = MonitorIdentity(
            source_id=ref.source_id,
            segment=ref.segment,
            environment=ref.environment,
            application_id=ref.application_id,
            monitor_id=ref.monitor_id,
            entity_id=ref.entity_id,
        )

        try:
            evidence_ref = await self._repository.latest_evidence_ref_for_identity(identity)
        except Exception:
            return {"available": False, "reason": "repository_lookup_failed"}

        if evidence_ref is None:
            return {"available": False, "reason": "missing_evidence_snapshot", "monitor_id": ref.monitor_id, "entity_id": ref.entity_id}

        try:
            result = await self._repository.resolve_snapshot(evidence_ref)
        except Exception:
            return {"available": False, "reason": "repository_lookup_failed"}

        if result is None:
            return {"available": False, "reason": "missing_evidence_snapshot", "monitor_id": ref.monitor_id, "entity_id": ref.entity_id}

        # Defense in depth: the resolved snapshot's own embedded identity
        # must match the alert's labels exactly. A mismatch here would mean
        # the repository row drifted from what Prometheus is alerting
        # about -- never surface it as this alert's evidence.
        resolved_identity = (
            result.key.source_id,
            result.key.segment,
            result.key.environment,
            result.key.application_id,
            result.key.entity_id,
        )
        expected_identity = (ref.source_id, ref.segment, ref.environment, ref.application_id, ref.entity_id)
        if resolved_identity != expected_identity:
            return {
                "available": False,
                "reason": "entity_mismatch",
                "monitor_id": ref.monitor_id,
                "entity_id": ref.entity_id,
            }

        return {
            "available": True,
            "source_id": ref.source_id,
            "segment": ref.segment,
            "environment": ref.environment,
            "application_id": ref.application_id,
            "monitor_id": ref.monitor_id,
            "entity_id": ref.entity_id,
            "evaluated_at": result.evaluated_at,
            "data_status": result.data_status.value,
            "anomalous": result.anomalous,
            "reason": result.reason,
            "details": dict(result.details),
        }
