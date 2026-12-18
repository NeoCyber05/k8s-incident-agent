"""Recovery proof gate for smart-detector incident closure (Task 10).

An Alertmanager alert for a smart monitor can *resolve* for reasons that
have nothing to do with device recovery -- e.g. Prometheus losing scrape
data, or ``keep_firing_for`` lapsing on stale data. The design doc is
explicit: "alert resolved due to lost observation is not evidence of
device recovery". This module is the gate the chat-session maintenance
worker must pass through before it is allowed to close an incident whose
attached alerts include at least one ``detector: smart`` alert.

Unlike ``k8s_incident_agent.its.verification.ItsRecoveryVerifier`` (which verifies a
*remediation action* worked, by polling live Prometheus telemetry),
``SmartRecoveryGate`` verifies an *incident* may close, by reading the
smart monitor's own durable, already-committed lifecycle state (Task 7's
``SmartMonitorRepository``/Task 6's ``AlarmState``) -- never an unrelated
pre-existing health heuristic (e.g. the commissioned low-nighttime-bitrate
signal), and never live telemetry directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Union

select = None
AsyncSession = Any
from k8s_incident_agent.alerts.persistence import AlertRecordModel
IncidentAlertModel = None
from k8s_incident_agent.detection.smart.models import AlarmPhase
from k8s_incident_agent.detection.smart.repository import MonitorIdentity, SmartMonitorRepository

__all__ = [
    "DEFAULT_REQUIRED_NORMAL_STREAK",
    "DEFAULT_MAX_STATE_AGE_SECONDS",
    "RecoveryProof",
    "SmartRecoveryGate",
]

#: Number of consecutive NORMAL evaluations (``AlarmState.normal_streak``)
#: required after the alarm episode started before a smart-detector
#: incident may be closed.
DEFAULT_REQUIRED_NORMAL_STREAK = 5

#: A monitor state whose ``last_evaluated_at`` is older than this (seconds)
#: is treated as stale -- the worker may have stopped evaluating it -- and
#: can never by itself prove recovery.
DEFAULT_MAX_STATE_AGE_SECONDS = 900.0

_IDENTITY_LABELS = ("source_id", "segment", "environment", "application_id", "monitor_id", "entity_id")


def _ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


@dataclass(frozen=True, slots=True)
class RecoveryProof:
    """Outcome of one ``SmartRecoveryGate.check`` -- eligible, or not, and why.

    ``state_revisions`` and ``observation_ids`` record exactly which smart
    monitor state revisions / underlying observations were inspected, so the
    closure transaction can cheaply re-verify nothing changed between the
    read-only check and the commit (see ``SmartRecoveryGate.unchanged``).
    """

    incident_id: str
    eligible: bool
    reason: str
    checked_at: datetime
    state_revisions: tuple[tuple[MonitorIdentity, int], ...] = ()
    observation_ids: tuple[Optional[str], ...] = ()

    @property
    def is_smart_gated(self) -> bool:
        """False only for the "no smart alerts attached" short-circuit."""

        return self.reason != "no_smart_alerts"


from pymongo.asynchronous.database import AsyncDatabase


class SmartRecoveryGate:
    """Reads smart-monitor state to decide whether an incident may close."""

    def __init__(
        self,
        session_or_db: Union[AsyncSession, AsyncDatabase],
        *,
        required_normal_streak: int = DEFAULT_REQUIRED_NORMAL_STREAK,
        max_state_age_seconds: float = DEFAULT_MAX_STATE_AGE_SECONDS,
    ) -> None:
        if isinstance(session_or_db, AsyncDatabase):
            self.db: Optional[AsyncDatabase] = session_or_db
            self.session: Optional[AsyncSession] = None
        else:
            self.session = session_or_db
            self.db = None
        self._repo = SmartMonitorRepository(session_or_db)
        self.required_normal_streak = required_normal_streak
        self.max_state_age_seconds = max_state_age_seconds

    async def smart_identities(self, incident_id: str) -> list[MonitorIdentity]:
        """The deduplicated, canonically-ordered set of smart monitor identities for this incident's alerts."""
        if self.db is not None:
            return await self._smart_identities_mongo(incident_id)
        return await self._smart_identities_sql(incident_id)

    async def _smart_identities_mongo(self, incident_id: str) -> list[MonitorIdentity]:
        inc = await self.db.incidents.find_one({"_id": incident_id})
        alert_ids = list(inc.get("alert_ids", [])) if inc else []
        identities: dict[tuple, MonitorIdentity] = {}
        if alert_ids:
            cursor = self.db.alerts.find({"_id": {"$in": alert_ids}})
            async for row in cursor:
                labels = row.get("labels") or {}
                if str(labels.get("detector", "")).strip().lower() != "smart":
                    continue
                try:
                    values = {name: str(labels[name]) for name in _IDENTITY_LABELS}
                except KeyError:
                    continue
                if not all(values.values()):
                    continue
                identity = MonitorIdentity(**values)
                identities[tuple(values[name] for name in _IDENTITY_LABELS)] = identity
        return [identities[key] for key in sorted(identities)]

    async def _smart_identities_sql(self, incident_id: str) -> list[MonitorIdentity]:
        stmt = (
            select(AlertRecordModel)
            .join(IncidentAlertModel, IncidentAlertModel.alert_id == AlertRecordModel.id)
            .where(IncidentAlertModel.incident_id == incident_id)
        )
        rows = (await self.session.scalars(stmt)).all()
        identities: dict[tuple, MonitorIdentity] = {}
        for row in rows:
            labels = row.labels or {}
            if str(labels.get("detector", "")).strip().lower() != "smart":
                continue
            try:
                values = {name: str(labels[name]) for name in _IDENTITY_LABELS}
            except KeyError:
                continue
            if not all(values.values()):
                continue
            identity = MonitorIdentity(**values)
            identities[tuple(values[name] for name in _IDENTITY_LABELS)] = identity
        return [identities[key] for key in sorted(identities)]

    async def has_smart_alerts(self, incident_id: str) -> bool:
        return bool(await self.smart_identities(incident_id))

    async def check(self, incident_id: str, now: datetime) -> RecoveryProof:
        """Read-only: compute whether ``incident_id`` may currently close.

        Must be safe to call outside any write transaction -- it never
        claims a lease and never mutates anything.
        """

        identities = await self.smart_identities(incident_id)
        if not identities:
            return RecoveryProof(incident_id=incident_id, eligible=True, reason="no_smart_alerts", checked_at=now)

        revisions: list[tuple[MonitorIdentity, int]] = []
        observation_ids: list[Optional[str]] = []
        for identity in identities:
            try:
                state = await self._repo.current_state_for_identity(identity)
            except Exception:
                return RecoveryProof(
                    incident_id=incident_id,
                    eligible=False,
                    reason="error_reading_monitor_state",
                    checked_at=now,
                )
            if state is None:
                return RecoveryProof(
                    incident_id=incident_id, eligible=False, reason="missing_monitor_state", checked_at=now
                )

            revisions.append((identity, state.revision))
            observation_ids.append(state.last_observation_id)

            now_epoch = now.timestamp()
            age = now_epoch - state.last_evaluated_at
            if age > self.max_state_age_seconds:
                return RecoveryProof(
                    incident_id=incident_id,
                    eligible=False,
                    reason="stale_monitor_state",
                    checked_at=now,
                    state_revisions=tuple(revisions),
                    observation_ids=tuple(observation_ids),
                )
            if state.phase != AlarmPhase.NORMAL:
                return RecoveryProof(
                    incident_id=incident_id,
                    eligible=False,
                    reason=f"monitor_not_normal:{state.phase.value}",
                    checked_at=now,
                    state_revisions=tuple(revisions),
                    observation_ids=tuple(observation_ids),
                )
            if state.disposed:
                return RecoveryProof(
                    incident_id=incident_id,
                    eligible=False,
                    reason="monitor_disposed",
                    checked_at=now,
                    state_revisions=tuple(revisions),
                    observation_ids=tuple(observation_ids),
                )
            if state.normal_streak < self.required_normal_streak:
                return RecoveryProof(
                    incident_id=incident_id,
                    eligible=False,
                    reason="insufficient_normal_streak",
                    checked_at=now,
                    state_revisions=tuple(revisions),
                    observation_ids=tuple(observation_ids),
                )

        return RecoveryProof(
            incident_id=incident_id,
            eligible=True,
            reason="normal_streak_confirmed",
            checked_at=now,
            state_revisions=tuple(revisions),
            observation_ids=tuple(observation_ids),
        )

    async def unchanged(self, proof: RecoveryProof) -> bool:
        """Re-verify (inside the closure transaction) that nothing moved since ``proof`` was computed.

        Compares each checked monitor's *current* revision against the
        revision recorded in ``proof`` -- any mismatch means a new
        evaluation/config change committed after the read-only check, so the
        proof is stale and must not be trusted.
        """

        if not proof.state_revisions:
            return True
        for identity, revision in proof.state_revisions:
            current = await self._repo.current_state_for_identity(identity)
            if current is None or current.revision != revision:
                return False
        return True
