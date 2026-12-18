"""Incident read projection, queries, cursors, and aggregation repository for MongoDB."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import functools
from typing import Any
from fastapi import HTTPException, status

from k8s_incident_agent.chat_sessions.domain import IncidentStatus
from k8s_incident_agent.chat_sessions.incident_schemas import (
    IncidentDetailResponse,
    IncidentListItem,
    IncidentListResponse,
    IncidentSummaryResponse,
    LinkedAlertSummary,
    ObservedSubjectRef,
)
from k8s_incident_agent.platform_kernel.database_mongo import get_mongo_database


def _ensure_utc(dt: Any) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return None


SEVERITY_RANK = {"critical": 3, "warning": 2, "info": 1, "unknown": 0}
STATUS_RANK = {"OPEN": 0, "RECOVERY_PENDING": 1, "CLOSED": 2}


def current_severity(status: str, firing_values: list[str]) -> str:
    """Calculate current server-computed incident severity from firing alerts."""
    if status != IncidentStatus.OPEN.value and status != "OPEN":
        return "unknown"
    recognized = [val for val in firing_values if val in ("critical", "warning", "info")]
    if not recognized:
        return "unknown"
    return max(recognized, key=lambda val: SEVERITY_RANK.get(val, 0))


def _compute_incident_severity(status: str, firing_alerts: list[dict[str, Any]]) -> str:
    if status != "OPEN":
        return "unknown"
    firing_severities = [a.get("severity", "unknown") for a in firing_alerts]
    return current_severity(status, firing_severities)


def decode_correlation_rule_label(correlation_key: str | None) -> str:
    """Decode known correlation-key prefixes into human-readable grouping rules."""
    if not correlation_key or not isinstance(correlation_key, str):
        return "chưa rõ quy tắc gom nhóm"
    parts = correlation_key.split(":")
    if len(parts) < 3:
        return "chưa rõ quy tắc gom nhóm"
    prefix = parts[0]
    if prefix == "external":
        return "Gom nhóm theo khóa tương quan bên ngoài"
    elif prefix == "lab":
        return "Gom nhóm theo phiên bản lab"
    elif prefix == "alertmanager":
        return "Gom nhóm theo Alertmanager"
    elif prefix == "fingerprint":
        return "Gom nhóm theo fingerprint cảnh báo"
    return "chưa rõ quy tắc gom nhóm"


def build_primary_subject_ref(
    primary_target_id: str | None,
    first_alert_labels: dict[str, Any] | None,
    catalog: Any | None = None,
) -> ObservedSubjectRef:
    """Build typed primary subject reference following v1 subject provenance."""
    if not primary_target_id:
        return ObservedSubjectRef(
            kind="unknown",
            id="unknown",
            display_name="chưa xác định đối tượng",
        )

    app_label = None
    if first_alert_labels and isinstance(first_alert_labels, dict):
        app_label = first_alert_labels.get("application_id")

    if app_label == primary_target_id and catalog is not None:
        try:
            app = catalog.get(primary_target_id)
            if app is not None:
                return ObservedSubjectRef(
                    kind="application",
                    id=primary_target_id,
                    display_name=getattr(app, "display_name", primary_target_id),
                )
        except Exception:
            pass

    return ObservedSubjectRef(
        kind="unknown",
        id=primary_target_id,
        display_name=primary_target_id,
    )


def encode_incident_cursor(
    status_rank: int,
    severity_rank: int,
    activity_at: datetime,
    incident_id: str,
) -> str:
    raw = f"{status_rank}|{severity_rank}|{activity_at.isoformat()}|{incident_id}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("utf-8")


def decode_incident_cursor(cursor_str: str) -> tuple[int, int, datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor_str.encode("utf-8")).decode("utf-8")
        parts = raw.split("|", 3)
        if len(parts) != 4:
            raise ValueError("Invalid cursor format")
        st_rank = int(parts[0])
        sev_rank = int(parts[1])
        dt = datetime.fromisoformat(parts[2])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        inc_id = parts[3]
        return st_rank, sev_rank, dt, inc_id
    except Exception as ex:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid cursor: {ex}",
        ) from ex


class IncidentReadRepository:
    """Read projection and bounded queries for IncidentCase on MongoDB."""

    def __init__(self, session: Any, catalog: Any | None = None) -> None:
        self.session = session
        self.catalog = catalog

    @property
    def db(self) -> Any:
        if hasattr(self.session, "incidents"):
            return self.session
        return get_mongo_database()

    async def list(
        self,
        *,
        status_filter: str | None = None,
        severity_filter: str | None = None,
        subject_kind_filter: str | None = None,
        search: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> IncidentListResponse:
        db = self.db
        query: dict[str, Any] = {}
        if status_filter:
            query["status"] = status_filter
        if search and search.strip():
            term = search.strip()
            query["$or"] = [
                {"title": {"$regex": term, "$options": "i"}},
                {"_id": {"$regex": term, "$options": "i"}},
                {"primary_target_id": {"$regex": term, "$options": "i"}},
            ]

        cursor_res = db.incidents.find(query)
        raw_incidents = [doc async for doc in cursor_res]

        if not raw_incidents:
            return IncidentListResponse(items=[], next_cursor=None, total=0)

        incident_ids = [doc["_id"] for doc in raw_incidents]

        ia_cursor = db.incident_alerts.find({"incident_id": {"$in": incident_ids}})
        all_links = [doc async for doc in ia_cursor]

        alert_ids = list({link["alert_id"] for link in all_links if "alert_id" in link})
        alerts_map: dict[str, dict[str, Any]] = {}
        if alert_ids:
            a_cursor = db.alerts.find({"_id": {"$in": alert_ids}})
            async for a_doc in a_cursor:
                alerts_map[a_doc["_id"]] = a_doc

        links_by_inc: dict[str, list[dict[str, Any]]] = {}
        first_alert_labels: dict[str, dict[str, Any]] = {}
        alert_counts: dict[str, int] = {}

        for link in all_links:
            inc_id = link["incident_id"]
            links_by_inc.setdefault(inc_id, []).append(link)
            alert_counts[inc_id] = alert_counts.get(inc_id, 0) + 1

        for inc_id, links in links_by_inc.items():
            links.sort(
                key=lambda l: (
                    _ensure_utc(l.get("attached_at")) or datetime.min.replace(tzinfo=timezone.utc),
                    l.get("alert_id", ""),
                )
            )
            first_alert_id = links[0].get("alert_id")
            if first_alert_id and first_alert_id in alerts_map:
                first_alert_labels[inc_id] = alerts_map[first_alert_id].get("labels") or {}

        enriched: list[dict[str, Any]] = []
        for inc in raw_incidents:
            inc_id = inc["_id"]
            inc_status = inc.get("status", "OPEN")
            links = links_by_inc.get(inc_id, [])
            firing_alerts = [
                alerts_map[l["alert_id"]]
                for l in links
                if l.get("resolved_at") is None and l.get("alert_id") in alerts_map
            ]
            cur_sev = _compute_incident_severity(inc_status, firing_alerts)

            if severity_filter and cur_sev != severity_filter:
                continue

            primary_subject = build_primary_subject_ref(
                inc.get("primary_target_id"),
                first_alert_labels.get(inc_id),
                self.catalog,
            )
            if subject_kind_filter and primary_subject.kind != subject_kind_filter:
                continue

            st_rank = STATUS_RANK.get(inc_status, 2)
            sev_rank = SEVERITY_RANK.get(cur_sev, 0)
            activity_at = (
                _ensure_utc(inc.get("last_operational_activity_at"))
                or _ensure_utc(inc.get("opened_at"))
                or datetime.now(timezone.utc)
            )

            enriched.append({
                "doc": inc,
                "cur_sev": cur_sev,
                "st_rank": st_rank,
                "sev_rank": sev_rank,
                "activity_at": activity_at,
                "primary_subject": primary_subject,
                "alert_count": alert_counts.get(inc_id, 0),
            })

        total = len(enriched)

        def compare_incidents(a: dict[str, Any], b: dict[str, Any]) -> int:
            if a["st_rank"] != b["st_rank"]:
                return -1 if a["st_rank"] < b["st_rank"] else 1
            if a["sev_rank"] != b["sev_rank"]:
                return -1 if a["sev_rank"] > b["sev_rank"] else 1
            if a["activity_at"] != b["activity_at"]:
                return -1 if a["activity_at"] > b["activity_at"] else 1
            if a["doc"]["_id"] != b["doc"]["_id"]:
                return -1 if a["doc"]["_id"] > b["doc"]["_id"] else 1
            return 0

        enriched.sort(key=functools.cmp_to_key(compare_incidents))

        if cursor:
            c_st, c_sev, c_dt, c_id = decode_incident_cursor(cursor)
            filtered = []
            for item in enriched:
                st = item["st_rank"]
                sev = item["sev_rank"]
                act = item["activity_at"]
                iid = item["doc"]["_id"]
                if (
                    st > c_st
                    or (st == c_st and sev < c_sev)
                    or (st == c_st and sev == c_sev and act < c_dt)
                    or (st == c_st and sev == c_sev and act == c_dt and iid < c_id)
                ):
                    filtered.append(item)
            enriched = filtered

        has_next = len(enriched) > limit
        page = enriched[:limit]

        items = [
            IncidentListItem(
                id=x["doc"]["_id"],
                title=x["doc"].get("title", ""),
                status=IncidentStatus(x["doc"].get("status", "OPEN")),
                current_severity=x["cur_sev"],
                primary_subject=x["primary_subject"],
                alert_count=x["alert_count"],
                opened_at=_ensure_utc(x["doc"].get("opened_at")),
                last_operational_activity_at=_ensure_utc(x["activity_at"]),
                activity_time_estimated=bool(x["doc"].get("activity_time_estimated", False)),
            )
            for x in page
        ]

        next_cursor = None
        if has_next and page:
            last = page[-1]
            next_cursor = encode_incident_cursor(
                last["st_rank"],
                last["sev_rank"],
                _ensure_utc(last["activity_at"]),
                last["doc"]["_id"],
            )

        return IncidentListResponse(items=items, next_cursor=next_cursor, total=total)

    async def summary(self) -> IncidentSummaryResponse:
        db = self.db
        open_cnt = await db.incidents.count_documents({"status": "OPEN"})
        rec_cnt = await db.incidents.count_documents({"status": "RECOVERY_PENDING"})
        closed_cnt = await db.incidents.count_documents({"status": "CLOSED"})

        crit_cnt = 0
        warn_cnt = 0
        info_cnt = 0
        unknown_sev_cnt = 0

        open_cursor = db.incidents.find({"status": "OPEN"}, {"_id": 1})
        open_ids = [d["_id"] async for d in open_cursor]

        if open_ids:
            ia_cursor = db.incident_alerts.find({
                "incident_id": {"$in": open_ids},
                "resolved_at": None,
            })
            firing_links = [d async for d in ia_cursor]
            alert_ids = list({d["alert_id"] for d in firing_links if "alert_id" in d})
            alerts_map: dict[str, dict[str, Any]] = {}
            if alert_ids:
                a_cursor = db.alerts.find({"_id": {"$in": alert_ids}}, {"severity": 1})
                async for a in a_cursor:
                    alerts_map[a["_id"]] = a

            firing_by_inc: dict[str, list[dict[str, Any]]] = {}
            for link in firing_links:
                inc_id = link["incident_id"]
                aid = link.get("alert_id")
                if aid and aid in alerts_map:
                    firing_by_inc.setdefault(inc_id, []).append(alerts_map[aid])

            for inc_id in open_ids:
                firing = firing_by_inc.get(inc_id, [])
                sev = _compute_incident_severity("OPEN", firing)
                if sev == "critical":
                    crit_cnt += 1
                elif sev == "warning":
                    warn_cnt += 1
                elif sev == "info":
                    info_cnt += 1
                else:
                    unknown_sev_cnt += 1
        else:
            unknown_sev_cnt = 0

        return IncidentSummaryResponse(
            open_count=open_cnt,
            recovery_pending_count=rec_cnt,
            closed_count=closed_cnt,
            critical_count=crit_cnt,
            warning_count=warn_cnt,
            info_count=info_cnt,
            unknown_severity_count=unknown_sev_cnt,
        )

    async def get_detail(self, incident_id: str) -> IncidentDetailResponse | None:
        db = self.db
        inc = await db.incidents.find_one({"_id": incident_id})
        if inc is None:
            return None

        sess_doc = await db.chat_sessions.find_one({"incident_id": incident_id}, {"_id": 1})
        session_id = sess_doc["_id"] if sess_doc else None

        links_cursor = db.incident_alerts.find({"incident_id": incident_id}).sort([
            ("attached_at", 1),
            ("alert_id", 1),
        ])
        links = [d async for d in links_cursor]
        alert_ids = [l["alert_id"] for l in links if "alert_id" in l]

        alerts_map: dict[str, dict[str, Any]] = {}
        if alert_ids:
            a_cursor = db.alerts.find({"_id": {"$in": alert_ids}})
            async for a in a_cursor:
                alerts_map[a["_id"]] = a

        latest_rcas: dict[str, tuple[str, str]] = {}
        if alert_ids:
            rca_cursor = db.rca_runs.find({"alert_id": {"$in": alert_ids}}).sort([
                ("analysis_version", -1),
                ("started_at", -1),
            ])
            async for r in rca_cursor:
                aid = r.get("alert_id")
                if aid and aid not in latest_rcas:
                    latest_rcas[aid] = (r["_id"], r.get("state"))

        firing_severities = [
            alerts_map[l["alert_id"]].get("severity", "unknown")
            for l in links
            if l.get("resolved_at") is None and l.get("alert_id") in alerts_map
        ]
        sev = current_severity(inc.get("status", "OPEN"), firing_severities)

        first_labels = None
        if links and links[0].get("alert_id") in alerts_map:
            first_labels = alerts_map[links[0]["alert_id"]].get("labels")

        primary_subject = build_primary_subject_ref(
            inc.get("primary_target_id"),
            first_labels,
            self.catalog,
        )

        alert_summaries: list[LinkedAlertSummary] = []
        for link in links:
            aid = link.get("alert_id")
            alert_m = alerts_map.get(aid, {})
            rca_info = latest_rcas.get(aid)
            alert_summaries.append(
                LinkedAlertSummary(
                    id=alert_m.get("_id", aid),
                    fingerprint=alert_m.get("fingerprint", link.get("fingerprint_snapshot", "")),
                    alert_name=alert_m.get("alert_name", ""),
                    service=alert_m.get("service", ""),
                    environment=alert_m.get("environment", ""),
                    severity=alert_m.get("severity", "unknown"),
                    status=alert_m.get("status", "FIRING"),
                    starts_at=_ensure_utc(alert_m.get("starts_at")),
                    ends_at=_ensure_utc(alert_m.get("ends_at")),
                    labels=alert_m.get("labels") or {},
                    annotations=alert_m.get("annotations") or {},
                    attached_at=_ensure_utc(link.get("attached_at")),
                    resolved_at=_ensure_utc(link.get("resolved_at")),
                    latest_rca_state=rca_info[1] if rca_info else None,
                    latest_rca_run_id=rca_info[0] if rca_info else None,
                )
            )

        correlation_key = inc.get("correlation_key", "")
        return IncidentDetailResponse(
            id=inc["_id"],
            title=inc.get("title", ""),
            status=IncidentStatus(inc.get("status", "OPEN")),
            current_severity=sev,
            primary_subject=primary_subject,
            correlation_key=correlation_key,
            correlation_rule_label=decode_correlation_rule_label(correlation_key),
            affected_subjects_status="unknown",
            opened_at=_ensure_utc(inc.get("opened_at")),
            recovery_started_at=_ensure_utc(inc.get("recovery_started_at")),
            close_after=_ensure_utc(inc.get("close_after")),
            closed_at=_ensure_utc(inc.get("closed_at")),
            last_operational_activity_at=_ensure_utc(inc.get("last_operational_activity_at")),
            activity_time_estimated=bool(inc.get("activity_time_estimated", False)),
            session_id=session_id,
            alerts=alert_summaries,
        )
