"""Incident read projection, queries, cursors, and aggregation repository."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from typing import Any
from fastapi import HTTPException, status
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.chat_sessions.domain import IncidentStatus
from aiops_its.chat_sessions.incident_schemas import (
    IncidentDetailResponse,
    IncidentListItem,
    IncidentListResponse,
    IncidentSummaryResponse,
    LinkedAlertSummary,
    ObservedSubjectRef,
)
from aiops_its.chat_sessions.persistence import (
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
    _ensure_utc,
)
from aiops_its.rca.persistence import RcaRunModel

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
    """Read projection and bounded SQL queries for IncidentCase."""

    def __init__(self, session: AsyncSession, catalog: Any | None = None) -> None:
        self.session = session
        self.catalog = catalog

    def _sql_expressions(self):
        has_firing_critical = exists().where(
            IncidentAlertModel.incident_id == IncidentCaseModel.id,
            IncidentAlertModel.alert_id == AlertRecordModel.id,
            IncidentAlertModel.resolved_at.is_(None),
            AlertRecordModel.severity == "critical",
        )
        has_firing_warning = exists().where(
            IncidentAlertModel.incident_id == IncidentCaseModel.id,
            IncidentAlertModel.alert_id == AlertRecordModel.id,
            IncidentAlertModel.resolved_at.is_(None),
            AlertRecordModel.severity == "warning",
        )
        has_firing_info = exists().where(
            IncidentAlertModel.incident_id == IncidentCaseModel.id,
            IncidentAlertModel.alert_id == AlertRecordModel.id,
            IncidentAlertModel.resolved_at.is_(None),
            AlertRecordModel.severity == "info",
        )

        sql_severity_rank = case(
            (
                IncidentCaseModel.status == IncidentStatus.OPEN.value,
                case(
                    (has_firing_critical, 3),
                    (has_firing_warning, 2),
                    (has_firing_info, 1),
                    else_=0,
                ),
            ),
            else_=0,
        )

        sql_current_severity = case(
            (
                IncidentCaseModel.status == IncidentStatus.OPEN.value,
                case(
                    (has_firing_critical, "critical"),
                    (has_firing_warning, "warning"),
                    (has_firing_info, "info"),
                    else_="unknown",
                ),
            ),
            else_="unknown",
        )

        sql_status_rank = case(
            (IncidentCaseModel.status == IncidentStatus.OPEN.value, 0),
            (IncidentCaseModel.status == IncidentStatus.RECOVERY_PENDING.value, 1),
            else_=2,
        )

        return sql_status_rank, sql_severity_rank, sql_current_severity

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
        sql_status_rank, sql_severity_rank, sql_current_severity = self._sql_expressions()

        base_conditions = []
        if status_filter:
            base_conditions.append(IncidentCaseModel.status == status_filter)
        if severity_filter:
            base_conditions.append(sql_current_severity == severity_filter)
        if search and search.strip():
            term = f"%{search.strip()}%"
            base_conditions.append(
                or_(
                    IncidentCaseModel.title.ilike(term),
                    IncidentCaseModel.id.ilike(term),
                    IncidentCaseModel.primary_target_id.ilike(term),
                )
            )

        # 1. Total matching count before cursor
        total_stmt = select(func.count(IncidentCaseModel.id)).where(*base_conditions)
        total = await self.session.scalar(total_stmt) or 0

        # 2. Cursor pagination condition
        query_conditions = list(base_conditions)
        if cursor:
            c_st_rank, c_sev_rank, c_dt, c_id = decode_incident_cursor(cursor)
            cursor_cond = or_(
                sql_status_rank > c_st_rank,
                and_(
                    sql_status_rank == c_st_rank,
                    sql_severity_rank < c_sev_rank,
                ),
                and_(
                    sql_status_rank == c_st_rank,
                    sql_severity_rank == c_sev_rank,
                    IncidentCaseModel.last_operational_activity_at < c_dt,
                ),
                and_(
                    sql_status_rank == c_st_rank,
                    sql_severity_rank == c_sev_rank,
                    IncidentCaseModel.last_operational_activity_at == c_dt,
                    IncidentCaseModel.id < c_id,
                ),
            )
            query_conditions.append(cursor_cond)

        stmt = (
            select(
                IncidentCaseModel,
                sql_status_rank.label("st_rank"),
                sql_severity_rank.label("sev_rank"),
                sql_current_severity.label("cur_sev"),
            )
            .where(*query_conditions)
            .order_by(
                sql_status_rank.asc(),
                sql_severity_rank.desc(),
                IncidentCaseModel.last_operational_activity_at.desc(),
                IncidentCaseModel.id.desc(),
            )
            .limit(limit + 1)
        )

        rows = (await self.session.execute(stmt)).all()
        has_next = len(rows) > limit
        page_rows = rows[:limit]

        if not page_rows:
            return IncidentListResponse(items=[], next_cursor=None, total=total)

        page_case_ids = [row[0].id for row in page_rows]

        # 3. Batch fetch alert counts
        counts_stmt = (
            select(IncidentAlertModel.incident_id, func.count(IncidentAlertModel.alert_id))
            .where(IncidentAlertModel.incident_id.in_(page_case_ids))
            .group_by(IncidentAlertModel.incident_id)
        )
        counts = dict((await self.session.execute(counts_stmt)).all())

        # 4. Batch fetch first attached alert for subject provenance
        first_alerts_stmt = (
            select(IncidentAlertModel.incident_id, AlertRecordModel.labels)
            .join(AlertRecordModel, IncidentAlertModel.alert_id == AlertRecordModel.id)
            .where(IncidentAlertModel.incident_id.in_(page_case_ids))
            .order_by(IncidentAlertModel.attached_at.asc(), IncidentAlertModel.alert_id.asc())
        )
        first_alerts_rows = (await self.session.execute(first_alerts_stmt)).all()
        first_alert_labels: dict[str, dict[str, Any]] = {}
        for inc_id, labels in first_alerts_rows:
            if inc_id not in first_alert_labels:
                first_alert_labels[inc_id] = labels or {}

        items: list[IncidentListItem] = []
        for case_model, st_rank, sev_rank, cur_sev in page_rows:
            primary_subject = build_primary_subject_ref(
                case_model.primary_target_id,
                first_alert_labels.get(case_model.id),
                self.catalog,
            )
            if subject_kind_filter and primary_subject.kind != subject_kind_filter:
                continue

            items.append(
                IncidentListItem(
                    id=case_model.id,
                    title=case_model.title,
                    status=IncidentStatus(case_model.status),
                    current_severity=cur_sev,
                    primary_subject=primary_subject,
                    alert_count=counts.get(case_model.id, 0),
                    opened_at=_ensure_utc(case_model.opened_at),
                    last_operational_activity_at=_ensure_utc(case_model.last_operational_activity_at),
                    activity_time_estimated=bool(case_model.activity_time_estimated),
                )
            )

        next_cursor = None
        if has_next and page_rows:
            last_model, last_st, last_sev, _ = page_rows[-1]
            next_cursor = encode_incident_cursor(
                last_st,
                last_sev,
                _ensure_utc(last_model.last_operational_activity_at),
                last_model.id,
            )

        return IncidentListResponse(items=items, next_cursor=next_cursor, total=total)

    async def summary(self) -> IncidentSummaryResponse:
        _, _, sql_current_severity = self._sql_expressions()

        open_cnt = await self.session.scalar(
            select(func.count(IncidentCaseModel.id)).where(IncidentCaseModel.status == IncidentStatus.OPEN.value)
        ) or 0
        rec_cnt = await self.session.scalar(
            select(func.count(IncidentCaseModel.id)).where(
                IncidentCaseModel.status == IncidentStatus.RECOVERY_PENDING.value
            )
        ) or 0
        closed_cnt = await self.session.scalar(
            select(func.count(IncidentCaseModel.id)).where(IncidentCaseModel.status == IncidentStatus.CLOSED.value)
        ) or 0

        crit_cnt = await self.session.scalar(
            select(func.count(IncidentCaseModel.id)).where(
                IncidentCaseModel.status == IncidentStatus.OPEN.value,
                sql_current_severity == "critical",
            )
        ) or 0
        warn_cnt = await self.session.scalar(
            select(func.count(IncidentCaseModel.id)).where(
                IncidentCaseModel.status == IncidentStatus.OPEN.value,
                sql_current_severity == "warning",
            )
        ) or 0
        info_cnt = await self.session.scalar(
            select(func.count(IncidentCaseModel.id)).where(
                IncidentCaseModel.status == IncidentStatus.OPEN.value,
                sql_current_severity == "info",
            )
        ) or 0
        unknown_sev_cnt = await self.session.scalar(
            select(func.count(IncidentCaseModel.id)).where(
                IncidentCaseModel.status == IncidentStatus.OPEN.value,
                sql_current_severity == "unknown",
            )
        ) or 0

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
        inc = await self.session.get(IncidentCaseModel, incident_id)
        if inc is None:
            return None

        # Linked chat session ID
        session_id = await self.session.scalar(
            select(ChatSessionModel.id).where(ChatSessionModel.incident_id == incident_id)
        )

        # Linked alerts
        alert_stmt = (
            select(IncidentAlertModel, AlertRecordModel)
            .join(AlertRecordModel, IncidentAlertModel.alert_id == AlertRecordModel.id)
            .where(IncidentAlertModel.incident_id == incident_id)
            .order_by(IncidentAlertModel.attached_at.asc(), IncidentAlertModel.alert_id.asc())
        )
        alert_rows = (await self.session.execute(alert_stmt)).all()

        # Latest RCA run per alert
        alert_ids = [a_model.id for _, a_model in alert_rows]
        latest_rcas: dict[str, tuple[str, str]] = {}
        if alert_ids:
            rca_stmt = (
                select(RcaRunModel)
                .where(RcaRunModel.alert_id.in_(alert_ids))
                .order_by(RcaRunModel.analysis_version.desc(), RcaRunModel.started_at.desc())
            )
            runs = (await self.session.scalars(rca_stmt)).all()
            for r in runs:
                if r.alert_id not in latest_rcas:
                    latest_rcas[r.alert_id] = (r.id, r.state)

        # Compute severity
        firing_severities = [a_model.severity for link, a_model in alert_rows if link.resolved_at is None]
        sev = current_severity(inc.status, firing_severities)

        first_labels = alert_rows[0][1].labels if alert_rows else None
        primary_subject = build_primary_subject_ref(
            inc.primary_target_id,
            first_labels,
            self.catalog,
        )

        alert_summaries: list[LinkedAlertSummary] = []
        for link, alert_m in alert_rows:
            rca_info = latest_rcas.get(alert_m.id)
            alert_summaries.append(
                LinkedAlertSummary(
                    id=alert_m.id,
                    fingerprint=alert_m.fingerprint,
                    alert_name=alert_m.alert_name,
                    service=alert_m.service,
                    environment=alert_m.environment,
                    severity=alert_m.severity,
                    status=alert_m.status,
                    starts_at=_ensure_utc(alert_m.starts_at),
                    ends_at=_ensure_utc(alert_m.ends_at),
                    labels=alert_m.labels or {},
                    annotations=alert_m.annotations or {},
                    attached_at=_ensure_utc(link.attached_at),
                    resolved_at=_ensure_utc(link.resolved_at),
                    latest_rca_state=rca_info[1] if rca_info else None,
                    latest_rca_run_id=rca_info[0] if rca_info else None,
                )
            )

        return IncidentDetailResponse(
            id=inc.id,
            title=inc.title,
            status=IncidentStatus(inc.status),
            current_severity=sev,
            primary_subject=primary_subject,
            correlation_key=inc.correlation_key,
            correlation_rule_label=decode_correlation_rule_label(inc.correlation_key),
            affected_subjects_status="unknown",
            opened_at=_ensure_utc(inc.opened_at),
            recovery_started_at=_ensure_utc(inc.recovery_started_at),
            close_after=_ensure_utc(inc.close_after),
            closed_at=_ensure_utc(inc.closed_at),
            last_operational_activity_at=_ensure_utc(inc.last_operational_activity_at),
            activity_time_estimated=bool(inc.activity_time_estimated),
            session_id=session_id,
            alerts=alert_summaries,
        )
