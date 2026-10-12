"""Topology-aware incident coordination for ITS alerts.

Runs inside the alert-ingestion transaction. For every ITS incident it
recomputes ROOT/SYMPTOM roles from all alerts attached to the incident, then:

* demotes alerts that became symptoms (queued RCA runs are superseded and
  pending notifications are marked SUPERSEDED) — this covers child alerts that
  arrived before their parent;
* reports alerts whose cause cleared more than the grace period ago so the
  caller can promote them to ROOT and start their own RCA;
* persists roles and the deterministic blast radius in the incident's
  ``context_snapshot["its"]`` (no schema migration required).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from prometheus_client import Counter
select = update = None
AsyncSession = Any
from aiops_its.alerts.persistence import AlertRecordModel
IncidentAlertModel = IncidentCaseModel = NotificationAttemptModel = RcaRunModel = None

from aiops_its.alerts.domain import AlertStatus
from aiops_its.its.inhibition import (
    InhibitionDecision,
    ScopedAlert,
    TopologyInhibitionPolicy,
    load_configured_inhibition_rules,
)
from aiops_its.its.topology import Topology, load_configured_topology
from aiops_its.notifications.domain import NotificationPhase, NotificationState
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaState

logger = get_logger("aiops_its.its.incidents")

SNAPSHOT_KEY = "its"
SUPERSEDED_ERROR_CODE = "ITS_SUPERSEDED_BY_ROOT"

ITS_ALERTS_INHIBITED = Counter(
    "aiops_its_alerts_inhibited_total",
    "ITS alerts classified as downstream symptoms of an upstream cause.",
    ["rule"],
)
ITS_SYMPTOMS_PROMOTED = Counter(
    "aiops_its_symptoms_promoted_total",
    "ITS symptom alerts promoted to root after their cause cleared.",
)
ITS_RUNS_SUPERSEDED = Counter(
    "aiops_its_rca_runs_superseded_total",
    "Queued RCA runs cancelled because their alert became a symptom.",
)


@dataclass(frozen=True)
class ItsAlertContext:
    node_id: str | None
    site_id: str

    @property
    def scope(self) -> str:
        return self.site_id


@dataclass
class ReconcileResult:
    roles: dict[str, InhibitionDecision] = field(default_factory=dict)
    demoted: list[str] = field(default_factory=list)
    promoted: list[str] = field(default_factory=list)

    def is_symptom(self, alert_id: str) -> bool:
        decision = self.roles.get(alert_id)
        return decision is not None and decision.role == "symptom"


def is_its_alert(labels: Mapping[str, Any] | None) -> bool:
    return bool(getattr(settings, "ITS_MODULE_ENABLED", False)) and str(
        (labels or {}).get("domain", "")
    ).lower() == "its"


def resolve_its_context(labels: Mapping[str, Any], topology: Topology) -> ItsAlertContext | None:
    """Map an ITS alert onto the topology; None keeps the generic flow."""
    if not is_its_alert(labels):
        return None
    node = topology.node_for_labels(labels)
    if node is not None:
        return ItsAlertContext(node_id=node.id, site_id=node.site_id)
    site = str(labels.get("site") or "").strip()
    if site and site in topology:
        return ItsAlertContext(node_id=site, site_id=site)
    return None


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from aiops_its.alerts.documents import alert_from_document
from aiops_its.chat_sessions.documents import incident_from_document


class ItsIncidentCoordinator:
    def __init__(
        self,
        session: AsyncSession | AsyncDatabase,
        *,
        topology: Topology | None = None,
        policy: TopologyInhibitionPolicy | None = None,
        grace_seconds: int | None = None,
    ) -> None:
        self.session = session
        self.topology = topology or load_configured_topology()
        self.policy = policy or TopologyInhibitionPolicy(self.topology, load_configured_inhibition_rules())
        self.grace = timedelta(
            seconds=grace_seconds
            if grace_seconds is not None
            else settings.ITS_SYMPTOM_PROMOTION_GRACE_SECONDS
        )

    def context_for(self, labels: Mapping[str, Any]) -> ItsAlertContext | None:
        return resolve_its_context(labels, self.topology)

    async def reconcile(
        self, incident_id: str, now: datetime, mongo_session: AsyncClientSession | None = None
    ) -> ReconcileResult:
        if isinstance(self.session, AsyncDatabase):
            return await self._reconcile_mongo(incident_id, now, mongo_session)
        incident = await self.session.get(IncidentCaseModel, incident_id)
        if incident is None:
            return ReconcileResult()

        rows = (
            await self.session.scalars(
                select(AlertRecordModel)
                .join(IncidentAlertModel, IncidentAlertModel.alert_id == AlertRecordModel.id)
                .where(IncidentAlertModel.incident_id == incident_id)
            )
        ).all()

        now = _utc(now) or datetime.now(timezone.utc)
        cause_names = self.policy.cause_alert_names
        scoped: list[ScopedAlert] = []
        nodes: dict[str, str | None] = {}
        names: dict[str, str] = {}
        for row in rows:
            node = self.topology.node_for_labels(row.labels or {})
            nodes[row.id] = node.id if node else None
            names[row.id] = row.alert_name
            active = row.status == AlertStatus.FIRING.value
            if not active:
                ended = _utc(row.ends_at)
                # A cause that just cleared still explains its symptoms for
                # the grace period, so recovering devices are not promoted.
                if row.alert_name not in cause_names or ended is None or now - ended > self.grace:
                    continue
            scoped.append(
                ScopedAlert(
                    alert_id=row.id,
                    alert_name=row.alert_name,
                    node_id=nodes[row.id],
                    starts_at=_utc(row.starts_at) or now,
                    active=active,
                )
            )

        roles = self.policy.assign_roles(scoped)
        snapshot = dict(incident.context_snapshot or {})
        state = dict(snapshot.get(SNAPSHOT_KEY) or {})
        previous: dict[str, Any] = dict(state.get("roles") or {})

        result = ReconcileResult(roles=roles)
        for alert_id, decision in sorted(roles.items()):
            before = (previous.get(alert_id) or {}).get("role")
            if decision.role == "symptom" and before != "symptom":
                ITS_ALERTS_INHIBITED.labels(rule=decision.rule or "unknown").inc()
                if before == "root":
                    result.demoted.append(alert_id)
                    await self._supersede_pending_work(alert_id, now)
                logger.info(
                    "ITS alert classified as symptom",
                    extra={"alert_id": alert_id, "cause_alert_id": decision.cause_alert_id, "rule": decision.rule},
                )
            elif decision.role == "root" and before == "symptom":
                ITS_SYMPTOMS_PROMOTED.inc()
                result.promoted.append(alert_id)

        merged_roles = dict(previous)
        for alert_id, decision in roles.items():
            merged_roles[alert_id] = {
                "role": decision.role,
                "alert_name": names.get(alert_id),
                "cause_alert_id": decision.cause_alert_id,
                "rule": decision.rule,
                "reason": decision.reason,
                "node_id": nodes.get(alert_id),
                "updated_at": now.isoformat(),
            }

        root_nodes = sorted(
            {
                nodes[alert_id]
                for alert_id, decision in roles.items()
                if decision.role == "root" and nodes.get(alert_id)
            }
        )
        if root_nodes:
            state["blast_radius"] = self.topology.blast_radius(root_nodes).as_dict()
            state["root_nodes"] = root_nodes
            incident.title = self._title_for(roles, nodes, names) or incident.title
        sites = sorted({self.topology.site_of(node) for node in nodes.values() if node})
        if sites:
            state["sites"] = sites
        state["roles"] = merged_roles
        state["updated_at"] = now.isoformat()
        snapshot[SNAPSHOT_KEY] = state
        # Reassign so SQLAlchemy detects the JSON change.
        incident.context_snapshot = snapshot
        await self.session.flush()
        return result

    async def _reconcile_mongo(
        self, incident_id: str, now: datetime, mongo_session: AsyncClientSession | None
    ) -> ReconcileResult:
        inc_doc = await self.session.incidents.find_one({"_id": incident_id}, session=mongo_session)
        if inc_doc is None:
            return ReconcileResult()
        incident = incident_from_document(inc_doc)

        link_cursor = self.session.incident_alerts.find({"incident_id": incident_id}, session=mongo_session)
        alert_ids = [d["alert_id"] async for d in link_cursor]
        if not alert_ids:
            return ReconcileResult()

        alerts_cursor = self.session.alerts.find({"_id": {"$in": alert_ids}}, session=mongo_session)
        rows = [alert_from_document(d) async for d in alerts_cursor]

        now = _utc(now) or datetime.now(timezone.utc)
        cause_names = self.policy.cause_alert_names
        scoped: list[ScopedAlert] = []
        nodes: dict[str, str | None] = {}
        names: dict[str, str] = {}
        for row in rows:
            node = self.topology.node_for_labels(row.labels or {})
            nodes[row.id] = node.id if node else None
            names[row.id] = row.alert_name
            active = row.status == AlertStatus.FIRING
            if not active:
                ended = _utc(row.ends_at)
                if row.alert_name not in cause_names or ended is None or now - ended > self.grace:
                    continue
            scoped.append(
                ScopedAlert(
                    alert_id=row.id,
                    alert_name=row.alert_name,
                    node_id=nodes[row.id],
                    starts_at=_utc(row.starts_at) or now,
                    active=active,
                )
            )

        roles = self.policy.assign_roles(scoped)
        snapshot = dict(incident.context_snapshot or {})
        state = dict(snapshot.get(SNAPSHOT_KEY) or {})
        previous: dict[str, Any] = dict(state.get("roles") or {})

        result = ReconcileResult(roles=roles)
        for alert_id, decision in sorted(roles.items()):
            before = (previous.get(alert_id) or {}).get("role")
            if decision.role == "symptom" and before != "symptom":
                ITS_ALERTS_INHIBITED.labels(rule=decision.rule or "unknown").inc()
                if before == "root":
                    result.demoted.append(alert_id)
                    await self._supersede_pending_work(alert_id, now, mongo_session)
                logger.info(
                    "ITS alert classified as symptom",
                    extra={"alert_id": alert_id, "cause_alert_id": decision.cause_alert_id, "rule": decision.rule},
                )
            elif decision.role == "root" and before == "symptom":
                ITS_SYMPTOMS_PROMOTED.inc()
                result.promoted.append(alert_id)

        merged_roles = dict(previous)
        for alert_id, decision in roles.items():
            merged_roles[alert_id] = {
                "role": decision.role,
                "alert_name": names.get(alert_id),
                "cause_alert_id": decision.cause_alert_id,
                "rule": decision.rule,
                "reason": decision.reason,
                "node_id": nodes.get(alert_id),
                "updated_at": now.isoformat(),
            }

        root_nodes = sorted(
            {
                nodes[alert_id]
                for alert_id, decision in roles.items()
                if decision.role == "root" and nodes.get(alert_id)
            }
        )
        new_title = incident.title
        if root_nodes:
            state["blast_radius"] = self.topology.blast_radius(root_nodes).as_dict()
            state["root_nodes"] = root_nodes
            new_title = self._title_for(roles, nodes, names) or incident.title
        sites = sorted({self.topology.site_of(node) for node in nodes.values() if node})
        if sites:
            state["sites"] = sites
        state["roles"] = merged_roles
        state["updated_at"] = now.isoformat()
        snapshot[SNAPSHOT_KEY] = state

        await self.session.incidents.update_one(
            {"_id": incident_id},
            {"$set": {"context_snapshot": snapshot, "title": new_title, "updated_at": now}},
            session=mongo_session,
        )
        return result

    def _title_for(
        self,
        roles: Mapping[str, InhibitionDecision],
        nodes: Mapping[str, str | None],
        names: Mapping[str, str],
    ) -> str | None:
        """Title the incident after its most upstream root, not its first alert."""
        roots = [
            (self.topology.depth(node_id), node_id, names.get(alert_id, ""))
            for alert_id, decision in roles.items()
            if decision.role == "root" and (node_id := nodes.get(alert_id))
        ]
        if not roots:
            return None
        _, node_id, alert_name = min(roots)
        site = self.topology.node(self.topology.site_of(node_id))
        extra = f" (+{len(roots) - 1})" if len(roots) > 1 else ""
        return f"{site.display_name or site.id} · {node_id} · {alert_name}{extra}"[:256]

    async def _supersede_pending_work(
        self, alert_id: str, now: datetime, mongo_session: AsyncClientSession | None = None
    ) -> None:
        if isinstance(self.session, AsyncDatabase):
            res = await self.session.rca_runs.update_many(
                {"alert_id": alert_id, "state": "QUEUED"},
                {
                    "$set": {
                        "state": "FAILED",
                        "error_code": SUPERSEDED_ERROR_CODE,
                        "completed_at": now,
                        "updated_at": now,
                    }
                },
                session=mongo_session,
            )
            if res.modified_count > 0:
                ITS_RUNS_SUPERSEDED.inc(res.modified_count)
            await self.session.notification_attempts.update_many(
                {
                    "alert_id": alert_id,
                    "phase": {"$in": ["INITIAL", "ENRICHMENT"]},
                    "state": {"$in": ["QUEUED", "PENDING", "RETRYING"]},
                },
                {"$set": {"state": "SUPERSEDED", "updated_at": now}},
                session=mongo_session,
            )
            return

        run_ids = (
            await self.session.scalars(
                select(RcaRunModel.id).where(
                    RcaRunModel.alert_id == alert_id,
                    RcaRunModel.state == RcaState.QUEUED.value,
                )
            )
        ).all()
        if run_ids:
            await self.session.execute(
                update(RcaRunModel)
                .where(RcaRunModel.id.in_(run_ids), RcaRunModel.state == RcaState.QUEUED.value)
                .values(
                    state=RcaState.FAILED.value,
                    error_code=SUPERSEDED_ERROR_CODE,
                    completed_at=now,
                    updated_at=now,
                )
            )
            ITS_RUNS_SUPERSEDED.inc(len(run_ids))
        await self.session.execute(
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.alert_id == alert_id,
                NotificationAttemptModel.phase.in_(
                    (NotificationPhase.INITIAL.value, NotificationPhase.ENRICHMENT.value)
                ),
                NotificationAttemptModel.state.in_(
                    (NotificationState.PENDING.value, NotificationState.RETRYING.value)
                ),
            )
            .values(state=NotificationState.SUPERSEDED.value, updated_at=now)
        )


async def notifications_suppressed(session: AsyncSession | Any, alert_id: str) -> bool:
    """True when the alert is currently a symptom in any active ITS incident."""
    from pymongo.asynchronous.database import AsyncDatabase
    if isinstance(session, AsyncDatabase):
        incident_ids = [
            link["incident_id"]
            async for link in session.incident_alerts.find({"alert_id": alert_id}, {"incident_id": 1})
        ]
        if not incident_ids:
            return False
        cursor = session.incidents.find({"_id": {"$in": incident_ids}}, {"context_snapshot": 1})
        async for incident in cursor:
            roles = ((incident.get("context_snapshot") or {}).get(SNAPSHOT_KEY) or {}).get("roles") or {}
            if (roles.get(alert_id) or {}).get("role") == "symptom":
                return True
        return False

    incidents = (
        await session.scalars(
            select(IncidentCaseModel)
            .join(IncidentAlertModel, IncidentAlertModel.incident_id == IncidentCaseModel.id)
            .where(IncidentAlertModel.alert_id == alert_id)
        )
    ).all()
    for incident in incidents:
        roles = ((incident.context_snapshot or {}).get(SNAPSHOT_KEY) or {}).get("roles") or {}
        if (roles.get(alert_id) or {}).get("role") == "symptom":
            return True
    return False
