"""Repository layer for IncidentCase, ChatSession, messages, runs, and events."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, case, exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.alerts.domain import AlertRecord
from aiops_its.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ChatChannelBinding,
    ChatHistoryMessage,
    ChatMessage,
    ChatRun,
    ChatRunClaim,
    ChatRunState,
    ChatSession,
    ChatSessionEvent,
    IncidentCase,
    IncidentStatus,
    MessageRole,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from aiops_its.chat_sessions.persistence import (
    ChatChannelBindingModel,
    ChatMessageModel,
    ChatRunModel,
    ChatSessionEventModel,
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
    _ensure_utc,
)
from aiops_its.platform_kernel.live_events import publish_live_event


# ==============================================================================
# EXCEPTIONS & DTOs
# ==============================================================================

class SessionNotFoundError(Exception):
    """Raised when a requested session is not found or not accessible."""
    pass


class SessionBusyError(Exception):
    """Raised when an active run already holds the lease on a session."""

    def __init__(self, active_run_id: str, message: str | None = None) -> None:
        self.active_run_id = active_run_id
        super().__init__(message or f"Session currently has an active run: {active_run_id}")


class SessionClosedError(Exception):
    """Raised when attempting to execute a write against a closed session."""

    def __init__(self, audit_url: str, message: str | None = None) -> None:
        self.audit_url = audit_url
        super().__init__(message or f"Session is closed and read-only. Audit URL: {audit_url}")


@dataclass(frozen=True)
class IncidentAttachment:
    incident: IncidentCase
    session: ChatSession
    created: bool


def _encode_cursor(dt: datetime, record_id: str) -> str:
    raw = f"{dt.isoformat()}|{record_id}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("utf-8")


def _decode_cursor(cursor_str: str) -> tuple[datetime, str]:
    raw = base64.urlsafe_b64decode(cursor_str.encode("utf-8")).decode("utf-8")
    dt_part, id_part = raw.split("|", 1)
    return datetime.fromisoformat(dt_part), id_part


def mark_operational_activity(model: IncidentCaseModel, at: datetime) -> None:
    current_at = _ensure_utc(model.last_operational_activity_at) or _ensure_utc(model.opened_at)
    at_utc = _ensure_utc(at)
    if current_at is None or (at_utc is not None and at_utc > current_at):
        model.last_operational_activity_at = at_utc
    model.activity_time_estimated = False


# ==============================================================================
# INCIDENT REPOSITORY
# ==============================================================================

class IncidentRepository:
    """Manages IncidentCase aggregates, correlation uniqueness, and alert attachments."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def attach_alert(
        self,
        *,
        alert: AlertRecord,
        correlation_key: str,
        title: str,
        now: datetime,
    ) -> IncidentAttachment:
        """Attach an alert to an existing open/recovering incident, or create a new incident case and chat session.

        Guarantees deterministic correlation and handles concurrent insertion races.
        """
        active_statuses = [IncidentStatus.OPEN.value, IncidentStatus.RECOVERY_PENDING.value]
        stmt = (
            select(IncidentCaseModel)
            .where(
                IncidentCaseModel.correlation_key == correlation_key,
                IncidentCaseModel.status.in_(active_statuses),
            )
            .with_for_update()
        )
        incident_model = await self.session.scalar(stmt)

        if incident_model is not None:
            # Active incident found - reuse
            if incident_model.status == IncidentStatus.RECOVERY_PENDING.value:
                incident_model.status = IncidentStatus.OPEN.value
                incident_model.recovery_started_at = None
                incident_model.close_after = None
                incident_model.updated_at = now
                mark_operational_activity(incident_model, now)

            # Link alert
            link_stmt = select(IncidentAlertModel).where(
                IncidentAlertModel.incident_id == incident_model.id,
                IncidentAlertModel.alert_id == alert.id,
            )
            link_model = await self.session.scalar(link_stmt)
            if link_model is not None:
                was_resolved = link_model.resolved_at is not None
                link_model.last_seen_at = now
                link_model.alert_version = getattr(alert, "version", 1)
                link_model.resolved_at = None
                if was_resolved:
                    mark_operational_activity(incident_model, now)
            else:
                link_model = IncidentAlertModel(
                    incident_id=incident_model.id,
                    alert_id=alert.id,
                    fingerprint=alert.fingerprint,
                    alert_version=getattr(alert, "version", 1),
                    correlation_rule="fingerprint",
                    attached_at=now,
                    last_seen_at=now,
                )
                self.session.add(link_model)
                mark_operational_activity(incident_model, now)

            session_stmt = select(ChatSessionModel).where(ChatSessionModel.incident_id == incident_model.id)
            session_model = await self.session.scalar(session_stmt)
            if session_model is None:
                chat_sess = ChatSession.for_incident(
                    incident_id=incident_model.id,
                    title=title,
                    now=now,
                    primary_target_id=incident_model.primary_target_id,
                )
                session_model = ChatSessionModel.from_domain(chat_sess)
                self.session.add(session_model)
            else:
                session_model.last_activity_at = now

            await self.session.flush()
            await publish_live_event(
                self.session,
                "incident.updated",
                {"incident_id": incident_model.id, "status": incident_model.status},
            )
            return IncidentAttachment(
                incident=incident_model.to_domain(),
                session=session_model.to_domain(),
                created=False,
            )

        # No active incident: create new incident and session atomically
        primary_target = None
        if hasattr(alert, "labels") and isinstance(alert.labels, dict):
            primary_target = alert.labels.get("application_id")
        if not primary_target and hasattr(alert, "service"):
            primary_target = alert.service

        incident_case = IncidentCase.open(
            correlation_key=correlation_key,
            title=title,
            primary_target_id=primary_target,
            now=now,
        )

        try:
            async with self.session.begin_nested():
                incident_model = IncidentCaseModel.from_domain(incident_case)
                self.session.add(incident_model)
                # The link and chat session reference this row by ID. Persist it first;
                # without an ORM relationship SQLAlchemy may insert children first.
                await self.session.flush()

                link_model = IncidentAlertModel(
                    incident_id=incident_case.id,
                    alert_id=alert.id,
                    fingerprint=alert.fingerprint,
                    alert_version=getattr(alert, "version", 1),
                    correlation_rule="fingerprint",
                    attached_at=now,
                    last_seen_at=now,
                )
                self.session.add(link_model)

                chat_sess = ChatSession.for_incident(
                    incident_id=incident_case.id,
                    title=title,
                    now=now,
                    primary_target_id=primary_target,
                )
                session_model = ChatSessionModel.from_domain(chat_sess)
                self.session.add(session_model)
                await self.session.flush()

                await publish_live_event(
                    self.session,
                    "incident.updated",
                    {"incident_id": incident_model.id, "status": incident_model.status},
                )
                return IncidentAttachment(
                    incident=incident_model.to_domain(),
                    session=session_model.to_domain(),
                    created=True,
                )
        except IntegrityError:
            # Concurrent transaction created active incident with this correlation_key
            incident_model = await self.session.scalar(stmt)
            if incident_model is None:
                raise

            link_model = IncidentAlertModel(
                incident_id=incident_model.id,
                alert_id=alert.id,
                fingerprint=alert.fingerprint,
                alert_version=getattr(alert, "version", 1),
                correlation_rule="fingerprint",
                attached_at=now,
                last_seen_at=now,
            )
            self.session.add(link_model)
            mark_operational_activity(incident_model, now)
            session_stmt = select(ChatSessionModel).where(ChatSessionModel.incident_id == incident_model.id)
            session_model = await self.session.scalar(session_stmt)
            if session_model is None:
                chat_sess = ChatSession.for_incident(
                    incident_id=incident_model.id,
                    title=title,
                    now=now,
                    primary_target_id=incident_model.primary_target_id,
                )
                session_model = ChatSessionModel.from_domain(chat_sess)
                self.session.add(session_model)
            await self.session.flush()

            await publish_live_event(
                self.session,
                "incident.updated",
                {"incident_id": incident_model.id, "status": incident_model.status},
            )
            return IncidentAttachment(
                incident=incident_model.to_domain(),
                session=session_model.to_domain(),
                created=False,
            )

    async def mark_alert_resolved(
        self, alert_id: str, now: datetime, grace_seconds: int = 600
    ) -> IncidentCase | None:
        """Mark an attached alert as resolved.

        If all attached alerts for this incident are resolved and the incident is OPEN,
        transitions it to RECOVERY_PENDING with close_after = now + grace_seconds.
        """
        stmt = (
            select(IncidentAlertModel, IncidentCaseModel)
            .join(IncidentCaseModel, IncidentAlertModel.incident_id == IncidentCaseModel.id)
            .where(
                IncidentAlertModel.alert_id == alert_id,
                IncidentCaseModel.status.in_([
                    IncidentStatus.OPEN.value,
                    IncidentStatus.RECOVERY_PENDING.value,
                ]),
            )
            .with_for_update()
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            return None

        alert_link, incident_model = row
        alert_link.resolved_at = now
        alert_link.last_seen_at = now
        mark_operational_activity(incident_model, now)

        all_links_stmt = select(IncidentAlertModel).where(
            IncidentAlertModel.incident_id == incident_model.id
        )
        all_links = (await self.session.scalars(all_links_stmt)).all()
        any_firing = any(link.resolved_at is None for link in all_links)

        if not any_firing and incident_model.status == IncidentStatus.OPEN.value:
            incident_model.status = IncidentStatus.RECOVERY_PENDING.value
            incident_model.recovery_started_at = now
            incident_model.close_after = now + timedelta(seconds=grace_seconds)
            incident_model.updated_at = now
            mark_operational_activity(incident_model, now)

        await self.session.flush()
        await publish_live_event(
            self.session,
            "incident.updated",
            {"incident_id": incident_model.id, "status": incident_model.status},
        )
        return incident_model.to_domain()

    async def reopen_for_alert(self, alert_id: str, now: datetime) -> IncidentCase | None:
        """If the linked incident is in RECOVERY_PENDING, cancel recovery and return to OPEN.

        Never reopens a CLOSED incident.
        """
        stmt = (
            select(IncidentCaseModel)
            .join(IncidentAlertModel, IncidentAlertModel.incident_id == IncidentCaseModel.id)
            .where(
                IncidentAlertModel.alert_id == alert_id,
                IncidentCaseModel.status == IncidentStatus.RECOVERY_PENDING.value,
            )
            .with_for_update()
        )
        incident_model = await self.session.scalar(stmt)
        if incident_model is None:
            return None

        incident_model.status = IncidentStatus.OPEN.value
        incident_model.recovery_started_at = None
        incident_model.close_after = None
        incident_model.updated_at = now
        mark_operational_activity(incident_model, now)
        await self.session.flush()
        await publish_live_event(
            self.session,
            "incident.updated",
            {"incident_id": incident_model.id, "status": incident_model.status},
        )
        return incident_model.to_domain()

    async def get_current_for_alert(self, alert_id: str) -> IncidentCase | None:
        """Find the currently relevant incident for an alert (active preferred, otherwise latest)."""
        stmt = (
            select(IncidentCaseModel)
            .join(IncidentAlertModel, IncidentAlertModel.incident_id == IncidentCaseModel.id)
            .where(IncidentAlertModel.alert_id == alert_id)
            .order_by(
                case(
                    (IncidentCaseModel.status == IncidentStatus.OPEN.value, 1),
                    (IncidentCaseModel.status == IncidentStatus.RECOVERY_PENDING.value, 2),
                    else_=3,
                ),
                IncidentAlertModel.attached_at.desc(),
                IncidentCaseModel.id.desc(),
            )
            .limit(1)
        )
        incident_model = await self.session.scalar(stmt)
        return incident_model.to_domain() if incident_model else None

    async def get(self, incident_id: str, for_update: bool = False) -> IncidentCase | None:
        stmt = select(IncidentCaseModel).where(IncidentCaseModel.id == incident_id)
        if for_update:
            stmt = stmt.with_for_update()
        incident_model = await self.session.scalar(stmt)
        return incident_model.to_domain() if incident_model else None

    async def claim_due_incident_closures(
        self, worker_id: str, now: datetime, lease_seconds: int = 300, limit: int = 10
    ) -> list[IncidentCase]:
        stmt = (
            select(IncidentCaseModel)
            .where(
                IncidentCaseModel.status == IncidentStatus.RECOVERY_PENDING.value,
                IncidentCaseModel.close_after.is_not(None),
                IncidentCaseModel.close_after <= now,
                or_(
                    IncidentCaseModel.lease_expires_at.is_(None),
                    IncidentCaseModel.lease_expires_at < now,
                ),
            )
            .order_by(IncidentCaseModel.close_after.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        models = (await self.session.scalars(stmt)).all()
        claimed: list[IncidentCase] = []
        for m in models:
            m.claim_token = str(uuid4())
            m.claimed_by = worker_id
            m.lease_expires_at = now + timedelta(seconds=lease_seconds)
            m.updated_at = now
            claimed.append(m.to_domain())
        await self.session.flush()
        return claimed


# ==============================================================================
# SESSION REPOSITORY
# ==============================================================================

class SessionRepository:
    """Manages ChatSession, ChatMessage, ChatRun concurrency, events, and channel bindings."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_adhoc(
        self,
        actor_id: str,
        scope: SessionScope,
        now: datetime,
        source: ActorSource = ActorSource.WEB,
        display_name: str | None = None,
    ) -> ChatSession:
        entity = ChatSession.new_adhoc(
            actor_id=actor_id,
            now=now,
            scope=scope,
            source=source,
            display_name=display_name,
        )
        model = ChatSessionModel.from_domain(entity)
        self.session.add(model)
        await self.session.flush()
        return model.to_domain()

    async def get(self, session_id: str, for_update: bool = False) -> ChatSession | None:
        stmt = select(ChatSessionModel).where(ChatSessionModel.id == session_id)
        if for_update:
            stmt = stmt.with_for_update()
        model = await self.session.scalar(stmt)
        return model.to_domain() if model else None

    async def get_by_incident(self, incident_id: str) -> ChatSession | None:
        stmt = select(ChatSessionModel).where(ChatSessionModel.incident_id == incident_id)
        model = await self.session.scalar(stmt)
        return model.to_domain() if model else None

    async def list_visible(
        self,
        actor_id: str | None = None,
        kind: SessionKind | str | None = None,
        status: SessionStatus | str | None = None,
        limit: int = 20,
        cursor: str | None = None,
        include_archived: bool = False,
        scope_type: str | None = None,
        actor: ChatActor | str | None = None,
    ) -> tuple[list[ChatSession], str | None]:
        """List sessions visible to actor: all incident sessions plus actor's own ad-hoc sessions.

        Orders by (last_activity_at DESC, id DESC).
        """
        resolved_actor_id = actor_id or (actor.actor_id if isinstance(actor, ChatActor) else str(actor or "web-operator"))
        visibility_cond = or_(
            ChatSessionModel.kind == SessionKind.INCIDENT.value,
            ChatSessionModel.created_by_actor_id == resolved_actor_id,
        )
        query = select(ChatSessionModel).where(visibility_cond)

        if kind is not None:
            kind_val = kind.value if hasattr(kind, "value") else str(kind)
            query = query.where(ChatSessionModel.kind == kind_val)
        if status is not None:
            status_val = status.value if hasattr(status, "value") else str(status)
            query = query.where(ChatSessionModel.status == status_val)
        elif not include_archived:
            query = query.where(ChatSessionModel.status != SessionStatus.ARCHIVED.value)

        if scope_type is not None:
            query = query.where(ChatSessionModel.scope_type == scope_type)

        if cursor:
            try:
                cursor_dt, cursor_id = _decode_cursor(cursor)
                cursor_cond = or_(
                    ChatSessionModel.last_activity_at < cursor_dt,
                    and_(
                        ChatSessionModel.last_activity_at == cursor_dt,
                        ChatSessionModel.id < cursor_id,
                    ),
                )
                query = query.where(cursor_cond)
            except Exception:
                pass

        query = query.order_by(
            ChatSessionModel.last_activity_at.desc(),
            ChatSessionModel.id.desc(),
        ).limit(limit + 1)

        result = (await self.session.scalars(query)).all()
        has_next = len(result) > limit
        items = result[:limit]

        next_cursor = None
        if has_next and items:
            last_item = items[-1]
            next_cursor = _encode_cursor(last_item.last_activity_at, last_item.id)

        return [m.to_domain() for m in items], next_cursor

    async def update_scope(
        self, session_id: str, scope: SessionScope, now: datetime
    ) -> ChatSession | None:
        model = await self.session.get(ChatSessionModel, session_id)
        if model is None:
            return None
        model.scope_type = scope.type.value if hasattr(scope.type, "value") else str(scope.type)
        model.target_id = scope.target_id
        model.suite_id = scope.suite_id
        model.scenario_id = scope.scenario_id
        model.lab_run_id = scope.lab_run_id
        model.updated_at = now
        await self.session.flush()
        return model.to_domain()

    async def archive(self, session_id: str, now: datetime) -> ChatSession | None:
        model = await self.session.get(ChatSessionModel, session_id)
        if model is None:
            return None
        model.status = SessionStatus.ARCHIVED.value
        model.archive_after = now
        model.updated_at = now
        await self.session.flush()
        return model.to_domain()

    async def activate(self, session_id: str, now: datetime) -> ChatSession | None:
        model = await self.session.get(ChatSessionModel, session_id)
        if model is None:
            return None
        model.status = SessionStatus.ACTIVE.value
        model.archive_after = None
        model.updated_at = now
        await self.session.flush()
        return model.to_domain()

    async def close(self, session_id: str, now: datetime) -> ChatSession | None:
        model = await self.session.get(ChatSessionModel, session_id)
        if model is None:
            return None
        model.status = SessionStatus.CLOSED.value
        model.closed_at = now
        model.updated_at = now
        await self.session.flush()
        return model.to_domain()

    async def require_writable(self, session_id: str, actor: ChatActor) -> ChatSession:
        """Validate session exists, is writable, and is accessible to actor.

        Reactivates archived ad-hoc sessions. Raises SessionClosedError or SessionNotFoundError.
        """
        model = await self.session.get(ChatSessionModel, session_id)
        if model is None:
            raise SessionNotFoundError(f"Session {session_id} not found")

        if model.status == SessionStatus.CLOSED.value:
            raise SessionClosedError(audit_url=f"/assistant/{session_id}")

        if model.kind == SessionKind.ADHOC.value and model.created_by_actor_id != actor.actor_id:
            raise SessionNotFoundError(f"Session {session_id} not accessible to actor {actor.actor_id}")

        if model.status == SessionStatus.ARCHIVED.value:
            model.status = SessionStatus.ACTIVE.value
            model.updated_at = datetime.now(timezone.utc)
            await self.session.flush()

        return model.to_domain()

    async def append_message(self, message: ChatMessage) -> None:
        model = ChatMessageModel.from_domain(message)
        self.session.add(model)
        session_model = await self.session.get(ChatSessionModel, message.session_id)
        if session_model is not None:
            session_model.last_activity_at = message.created_at
            session_model.updated_at = message.created_at
            if message.actor_source in (ActorSource.WEB, ActorSource.TELEGRAM):
                session_model.has_operator_activity = True
        await self.session.flush()

    async def add_user_message(
        self,
        session: ChatSession,
        run_id: str,
        actor: ChatActor,
        content: str,
        now: datetime,
    ) -> ChatMessage:
        """Persist a user input message and immediately append its public user_message event."""
        msg_id = str(uuid4())
        msg = ChatMessage(
            id=msg_id,
            session_id=session.id,
            run_id=run_id,
            role=MessageRole.USER,
            actor_source=actor.source,
            actor_id=actor.actor_id,
            actor_display_name=actor.display_name,
            content=content,
            created_at=now,
        )
        self.session.add(ChatMessageModel.from_domain(msg))

        session_model = await self.session.scalar(
            select(ChatSessionModel).where(ChatSessionModel.id == session.id).with_for_update()
        )
        if session_model is not None:
            session_model.last_activity_at = now
            session_model.updated_at = now
            session_model.has_operator_activity = True
            if session_model.kind == SessionKind.ADHOC.value:
                session_model.archive_after = now + timedelta(hours=24)

        # Also emit user_message event to audit timeline
        await self.append_event(
            session_id=session.id,
            run_id=run_id,
            event_type="user_message",
            payload={"message_id": msg_id, "content": content},
            actor_source=actor.source,
            actor_id=actor.actor_id,
            now=now,
        )
        await self.session.flush()
        return msg

    async def append_event(
        self,
        session_id: str,
        run_id: str | None,
        event_type: str,
        payload: dict[str, Any],
        actor_source: ActorSource,
        actor_id: str,
        now: datetime,
    ) -> ChatSessionEvent:
        """Lock session, increment sequence monotonically, and persist event."""
        session_model = await self.session.scalar(
            select(ChatSessionModel).where(ChatSessionModel.id == session_id).with_for_update()
        )
        if session_model is None:
            raise SessionNotFoundError(f"Session {session_id} not found")

        seq = session_model.next_event_sequence
        session_model.next_event_sequence += 1
        session_model.updated_at = now

        event_model = ChatSessionEventModel(
            id=str(uuid4()),
            session_id=session_id,
            run_id=run_id,
            sequence=seq,
            event_type=event_type,
            payload=payload or {},
            actor_source=actor_source.value if hasattr(actor_source, "value") else str(actor_source),
            actor_id=actor_id,
            created_at=now,
        )
        self.session.add(event_model)
        await self.session.flush()
        return event_model.to_domain()

    async def list_events(
        self,
        session_id: str,
        after: int = 0,
        limit: int = 100,
        after_sequence: int | None = None,
    ) -> list[ChatSessionEvent]:
        seq_after = after_sequence if after_sequence is not None else after
        stmt = (
            select(ChatSessionEventModel)
            .where(
                ChatSessionEventModel.session_id == session_id,
                ChatSessionEventModel.sequence > seq_after,
            )
            .order_by(ChatSessionEventModel.sequence.asc())
            .limit(limit)
        )
        models = (await self.session.scalars(stmt)).all()
        return [m.to_domain() for m in models]

    async def load_history(
        self, session_id: str, limit: int = 20, before_message_id: str | None = None
    ) -> list[ChatHistoryMessage]:
        stmt = select(ChatMessageModel).where(ChatMessageModel.session_id == session_id)
        if before_message_id is not None:
            target_msg = await self.session.get(ChatMessageModel, before_message_id)
            if target_msg is not None:
                stmt = stmt.where(
                    or_(
                        ChatMessageModel.created_at < target_msg.created_at,
                        and_(
                            ChatMessageModel.created_at == target_msg.created_at,
                            ChatMessageModel.id < target_msg.id,
                        ),
                    )
                )

        stmt = stmt.order_by(ChatMessageModel.created_at.desc(), ChatMessageModel.id.desc()).limit(limit)
        models = list((await self.session.scalars(stmt)).all())
        return [
            ChatHistoryMessage(
                id=m.id,
                role=m.role,
                content=m.content,
                created_at=_ensure_utc(m.created_at),
            )
            for m in reversed(models)
        ]

    async def claim_run(
        self, session_id: str, actor_id: str, now: datetime, lease_seconds: int = 300
    ) -> ChatRunClaim:
        """Lock session and claim an exclusive running execution token.

        Reclaims crashed runs whose lease has expired. Raises SessionBusyError or SessionClosedError.
        """
        session_model = await self.session.scalar(
            select(ChatSessionModel).where(ChatSessionModel.id == session_id).with_for_update()
        )
        if session_model is None:
            raise SessionNotFoundError(f"Session {session_id} not found")

        if session_model.status == SessionStatus.CLOSED.value:
            raise SessionClosedError(audit_url=f"/assistant/{session_id}")

        active_run = await self.session.scalar(
            select(ChatRunModel)
            .where(
                ChatRunModel.session_id == session_id,
                ChatRunModel.state == ChatRunState.RUNNING.value,
            )
            .with_for_update()
        )

        if active_run is not None:
            expires_at = _ensure_utc(active_run.lease_expires_at)
            if expires_at and expires_at > now:
                raise SessionBusyError(active_run.id)

            # Reclaim expired run
            active_run.state = ChatRunState.CANCELLED.value
            active_run.error_code = "LEASE_EXPIRED"
            active_run.completed_at = now
            await self.session.flush()

        run_id = str(uuid4())
        claim_token = str(uuid4())
        lease_expires_at = now + timedelta(seconds=lease_seconds)

        run_model = ChatRunModel(
            id=run_id,
            session_id=session_id,
            state=ChatRunState.RUNNING.value,
            claim_token=claim_token,
            claimed_by=actor_id,
            lease_expires_at=lease_expires_at,
            started_at=now,
            created_at=now,
        )
        self.session.add(run_model)
        await self.session.flush()
        return ChatRunClaim(run=run_model.to_domain())

    async def finish_run(
        self,
        run_id: str,
        claim_token: str,
        state: ChatRunState,
        now: datetime,
        error_code: str | None = None,
    ) -> bool:
        """Finish a run conditionally on matching claim_token (fencing token)."""
        run_model = await self.session.scalar(
            select(ChatRunModel).where(ChatRunModel.id == run_id).with_for_update()
        )
        if run_model is None:
            return False
        if run_model.claim_token != claim_token:
            return False
        if run_model.state != ChatRunState.RUNNING.value:
            return False

        run_model.state = state.value if hasattr(state, "value") else str(state)
        run_model.completed_at = now
        run_model.error_code = error_code
        await self.session.flush()
        return True

    async def recover_expired_runs(self, now: datetime) -> int:
        """Mark all expired running runs as CANCELLED."""
        stmt = (
            select(ChatRunModel)
            .where(
                ChatRunModel.state == ChatRunState.RUNNING.value,
                ChatRunModel.lease_expires_at <= now,
            )
            .with_for_update()
        )
        expired = (await self.session.scalars(stmt)).all()
        for run in expired:
            run.state = ChatRunState.CANCELLED.value
            run.error_code = "LEASE_EXPIRED"
            run.completed_at = now
        await self.session.flush()
        return len(expired)

    async def add_binding(
        self,
        session_id: str,
        chat_id: str,
        message_id: str,
        kind: BindingKind,
        notification_thread_id: str | None,
        now: datetime,
    ) -> ChatChannelBinding:
        stmt = select(ChatChannelBindingModel).where(
            ChatChannelBindingModel.channel == "TELEGRAM",
            ChatChannelBindingModel.external_chat_id == str(chat_id),
            ChatChannelBindingModel.external_message_id == str(message_id),
        )
        existing = await self.session.scalar(stmt)
        if existing is not None:
            existing.session_id = session_id
            existing.binding_kind = kind.value if hasattr(kind, "value") else str(kind)
            existing.notification_thread_id = notification_thread_id
            existing.created_at = now
            await self.session.flush()
            return existing.to_domain()

        binding = ChatChannelBindingModel(
            id=str(uuid4()),
            session_id=session_id,
            channel="TELEGRAM",
            external_chat_id=str(chat_id),
            external_message_id=str(message_id),
            binding_kind=kind.value if hasattr(kind, "value") else str(kind),
            notification_thread_id=notification_thread_id,
            created_at=now,
        )
        self.session.add(binding)
        await self.session.flush()
        return binding.to_domain()

    async def resolve_binding(
        self, chat_id: str, message_id: str
    ) -> ChatChannelBinding | None:
        stmt = select(ChatChannelBindingModel).where(
            ChatChannelBindingModel.channel == "TELEGRAM",
            ChatChannelBindingModel.external_chat_id == str(chat_id),
            ChatChannelBindingModel.external_message_id == str(message_id),
        )
        model = await self.session.scalar(stmt)
        return model.to_domain() if model else None

    async def is_session_bound_to_chat(self, session_id: str, chat_id: str) -> bool:
        stmt = select(
            exists().where(
                ChatChannelBindingModel.session_id == session_id,
                ChatChannelBindingModel.channel == "TELEGRAM",
                ChatChannelBindingModel.external_chat_id == str(chat_id),
            )
        )
        return bool(await self.session.scalar(stmt))

    async def claim_due_incident_closures(
        self, worker_id: str, now: datetime, lease_seconds: int = 300, limit: int = 10
    ) -> list[IncidentCase]:
        return await IncidentRepository(self.session).claim_due_incident_closures(
            worker_id=worker_id, now=now, lease_seconds=lease_seconds, limit=limit
        )

    async def close_incident_atomic(
        self, incident_id: str, claim_token: str, now: datetime, recovery_proof: Any | None = None
    ) -> bool:
        """Close a RECOVERY_PENDING incident under its claim lease.

        ``recovery_proof`` (``aiops_its.detection.smart.recovery.RecoveryProof``,
        passed only for incidents carrying at least one ``detector: smart``
        alert) must have been computed read-only *before* this transaction
        started. It is re-verified here, inside the lock, rather than
        trusted as-is: a new firing event or a smart monitor state revision
        change between the read-only check and this commit must prevent
        closure, never be silently papered over by a stale proof.
        """
        stmt = (
            select(IncidentCaseModel)
            .where(
                IncidentCaseModel.id == incident_id,
                IncidentCaseModel.claim_token == claim_token,
            )
            .with_for_update()
        )
        inc_model = await self.session.scalar(stmt)
        if inc_model is None or inc_model.status != IncidentStatus.RECOVERY_PENDING.value:
            return False

        # Recheck under lock that no linked alert is FIRING
        from aiops_its.alerts.persistence import AlertRecordModel
        from aiops_its.alerts.domain import AlertStatus

        firing_stmt = select(
            exists().where(
                IncidentAlertModel.incident_id == incident_id,
                IncidentAlertModel.alert_id == AlertRecordModel.id,
                AlertRecordModel.status == AlertStatus.FIRING.value,
            )
        )
        has_firing = bool(await self.session.scalar(firing_stmt))

        if recovery_proof is not None and getattr(recovery_proof, "is_smart_gated", False):
            if not recovery_proof.eligible:
                return False
            if has_firing:
                pass  # falls through to the shared reopen branch below
            else:
                from aiops_its.detection.smart.persistence import SmartMonitorStateModel

                # Lock the relevant smart monitor state rows in a fixed,
                # canonical (identity-sorted) order -- never in whatever
                # order the alerts happen to be attached -- so two closure
                # attempts touching overlapping monitors cannot deadlock.
                for identity, revision in sorted(
                    recovery_proof.state_revisions,
                    key=lambda pair: (
                        pair[0].source_id,
                        pair[0].segment,
                        pair[0].environment,
                        pair[0].application_id,
                        pair[0].monitor_id,
                        pair[0].entity_id,
                    ),
                ):
                    row_stmt = (
                        select(SmartMonitorStateModel)
                        .where(
                            SmartMonitorStateModel.source_id == identity.source_id,
                            SmartMonitorStateModel.segment == identity.segment,
                            SmartMonitorStateModel.environment == identity.environment,
                            SmartMonitorStateModel.application_id == identity.application_id,
                            SmartMonitorStateModel.monitor_id == identity.monitor_id,
                            SmartMonitorStateModel.entity_id == identity.entity_id,
                        )
                        .with_for_update()
                    )
                    row = await self.session.scalar(row_stmt)
                    if row is None or row.revision != revision:
                        # State moved (or disappeared) since the read-only
                        # proof was computed -- the proof is stale; refuse
                        # to close on it.
                        return False

        if has_firing:
            # Reopen incident
            inc_model.status = IncidentStatus.OPEN.value
            inc_model.recovery_started_at = None
            inc_model.close_after = None
            inc_model.claim_token = None
            inc_model.claimed_by = None
            inc_model.lease_expires_at = None
            inc_model.updated_at = now
            mark_operational_activity(inc_model, now)
            await self.session.flush()
            return False

        # Close incident
        inc_model.status = IncidentStatus.CLOSED.value
        inc_model.closed_at = now
        inc_model.claim_token = None
        inc_model.claimed_by = None
        inc_model.lease_expires_at = None
        inc_model.updated_at = now
        mark_operational_activity(inc_model, now)

        # Close linked session
        sess_stmt = (
            select(ChatSessionModel)
            .where(ChatSessionModel.incident_id == incident_id)
            .with_for_update()
        )
        sess_model = await self.session.scalar(sess_stmt)
        if sess_model is not None:
            sess_model.status = SessionStatus.CLOSED.value
            sess_model.closed_at = now
            sess_model.updated_at = now
            await self.append_event(
                session_id=sess_model.id,
                run_id=None,
                event_type="incident_status_changed",
                payload={"status": "CLOSED", "incident_id": incident_id},
                actor_source=ActorSource.SYSTEM,
                actor_id="system",
                now=now,
            )
        await self.session.flush()
        return True

    async def defer_incident_closure(
        self, incident_id: str, claim_token: str, defer_until: datetime
    ) -> bool:
        """Release a held closure claim and push ``close_after`` out to ``defer_until``.

        Used when a smart-detector incident's ``RecoveryProof`` is
        ineligible or unknown: the claim is released immediately (not held
        for the rest of the lease) and ``close_after`` moves to the future,
        so the maintenance worker's claim loop does not busy-spin
        re-claiming this incident on every tick.
        """
        stmt = (
            select(IncidentCaseModel)
            .where(
                IncidentCaseModel.id == incident_id,
                IncidentCaseModel.claim_token == claim_token,
            )
            .with_for_update()
        )
        inc_model = await self.session.scalar(stmt)
        if inc_model is None or inc_model.status != IncidentStatus.RECOVERY_PENDING.value:
            return False

        inc_model.close_after = defer_until
        inc_model.claim_token = None
        inc_model.claimed_by = None
        inc_model.lease_expires_at = None
        await self.session.flush()
        return True

    async def claim_due_archives(
        self, worker_id: str, now: datetime, lease_seconds: int = 300, limit: int = 10
    ) -> list[ChatSession]:
        stmt = (
            select(ChatSessionModel)
            .where(
                ChatSessionModel.kind == SessionKind.ADHOC.value,
                ChatSessionModel.status == SessionStatus.ACTIVE.value,
                ChatSessionModel.archive_after.is_not(None),
                ChatSessionModel.archive_after <= now,
                or_(
                    ChatSessionModel.lease_expires_at.is_(None),
                    ChatSessionModel.lease_expires_at < now,
                ),
            )
            .order_by(ChatSessionModel.archive_after.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        models = (await self.session.scalars(stmt)).all()
        claimed: list[ChatSession] = []
        for m in models:
            m.claim_token = str(uuid4())
            m.claimed_by = worker_id
            m.lease_expires_at = now + timedelta(seconds=lease_seconds)
            m.updated_at = now
            claimed.append(m.to_domain())
        await self.session.flush()
        return claimed

    async def complete_archive(
        self, session_id: str, claim_token: str, now: datetime
    ) -> bool:
        stmt = (
            select(ChatSessionModel)
            .where(
                ChatSessionModel.id == session_id,
                ChatSessionModel.claim_token == claim_token,
            )
            .with_for_update()
        )
        model = await self.session.scalar(stmt)
        if model is None:
            return False
        model.status = SessionStatus.ARCHIVED.value
        model.archive_after = None
        model.claim_token = None
        model.claimed_by = None
        model.lease_expires_at = None
        model.updated_at = now
        await self.session.flush()
        return True

    async def claim_pending_titles(
        self, worker_id: str, now: datetime, lease_seconds: int = 300, limit: int = 10
    ) -> list[ChatSession]:
        stmt = (
            select(ChatSessionModel)
            .where(
                ChatSessionModel.title_state.in_([
                    TitleState.PENDING.value,
                    TitleState.RETRYING.value,
                ]),
                or_(
                    ChatSessionModel.title_available_at.is_(None),
                    ChatSessionModel.title_available_at <= now,
                ),
                or_(
                    ChatSessionModel.lease_expires_at.is_(None),
                    ChatSessionModel.lease_expires_at < now,
                ),
            )
            .order_by(ChatSessionModel.title_available_at.asc().nulls_first())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        models = (await self.session.scalars(stmt)).all()
        claimed: list[ChatSession] = []
        for m in models:
            m.claim_token = str(uuid4())
            m.claimed_by = worker_id
            m.lease_expires_at = now + timedelta(seconds=lease_seconds)
            m.updated_at = now
            claimed.append(m.to_domain())
        await self.session.flush()
        return claimed

    async def complete_title(
        self, session_id: str, claim_token: str, title: str, source: TitleSource, now: datetime
    ) -> bool:
        stmt = (
            select(ChatSessionModel)
            .where(
                ChatSessionModel.id == session_id,
                ChatSessionModel.claim_token == claim_token,
            )
            .with_for_update()
        )
        model = await self.session.scalar(stmt)
        if model is None:
            return False
        model.title = title
        model.title_source = source.value if hasattr(source, "value") else str(source)
        model.title_state = TitleState.READY.value
        model.claim_token = None
        model.claimed_by = None
        model.lease_expires_at = None
        model.updated_at = now
        await self.session.flush()
        return True

    async def retry_title(
        self,
        session_id: str,
        claim_token: str,
        now: datetime,
        error_code: str,
        max_attempts: int = 3,
        retry_delay_seconds: int = 30,
        fallback_title: str | None = None,
    ) -> bool:
        stmt = (
            select(ChatSessionModel)
            .where(
                ChatSessionModel.id == session_id,
                ChatSessionModel.claim_token == claim_token,
            )
            .with_for_update()
        )
        model = await self.session.scalar(stmt)
        if model is None:
            return False
        model.title_attempt += 1
        model.claim_token = None
        model.claimed_by = None
        model.lease_expires_at = None
        model.updated_at = now

        if model.title_attempt >= max_attempts:
            model.title_state = TitleState.FAILED.value
            if fallback_title:
                model.title = fallback_title
                model.title_source = TitleSource.FALLBACK.value
        else:
            model.title_state = TitleState.RETRYING.value
            model.title_available_at = now + timedelta(seconds=retry_delay_seconds)

        await self.session.flush()
        return True

    async def recover_expired_maintenance_claims(self, now: datetime) -> int:
        recovered = 0
        inc_stmt = (
            select(IncidentCaseModel)
            .where(
                IncidentCaseModel.lease_expires_at.is_not(None),
                IncidentCaseModel.lease_expires_at <= now,
            )
            .with_for_update()
        )
        inc_expired = (await self.session.scalars(inc_stmt)).all()
        for inc in inc_expired:
            inc.claim_token = None
            inc.claimed_by = None
            inc.lease_expires_at = None
            inc.updated_at = now
            recovered += 1

        sess_stmt = (
            select(ChatSessionModel)
            .where(
                ChatSessionModel.lease_expires_at.is_not(None),
                ChatSessionModel.lease_expires_at <= now,
            )
            .with_for_update()
        )
        sess_expired = (await self.session.scalars(sess_stmt)).all()
        for sess in sess_expired:
            sess.claim_token = None
            sess.claimed_by = None
            sess.lease_expires_at = None
            sess.updated_at = now
            recovered += 1

        await self.session.flush()
        return recovered

    async def next_maintenance_due_at(self) -> datetime | None:
        from sqlalchemy import func

        inc_min = await self.session.scalar(
            select(func.min(IncidentCaseModel.close_after)).where(
                IncidentCaseModel.status == IncidentStatus.RECOVERY_PENDING.value
            )
        )
        sess_archive_min = await self.session.scalar(
            select(func.min(ChatSessionModel.archive_after)).where(
                ChatSessionModel.kind == SessionKind.ADHOC.value,
                ChatSessionModel.status == SessionStatus.ACTIVE.value,
            )
        )
        sess_title_min = await self.session.scalar(
            select(func.min(ChatSessionModel.title_available_at)).where(
                ChatSessionModel.title_state.in_([
                    TitleState.PENDING.value,
                    TitleState.RETRYING.value,
                ])
            )
        )
        candidates = [t for t in (inc_min, sess_archive_min, sess_title_min) if t is not None]
        return min(candidates) if candidates else None

    async def get_first_turn(self, session_id: str) -> tuple[str | None, str | None]:
        user_stmt = (
            select(ChatMessageModel.content)
            .where(
                ChatMessageModel.session_id == session_id,
                ChatMessageModel.role == MessageRole.USER.value,
            )
            .order_by(ChatMessageModel.created_at.asc(), ChatMessageModel.id.asc())
            .limit(1)
        )
        first_user = await self.session.scalar(user_stmt)

        asst_stmt = (
            select(ChatMessageModel.content)
            .where(
                ChatMessageModel.session_id == session_id,
                ChatMessageModel.role == MessageRole.ASSISTANT.value,
            )
            .order_by(ChatMessageModel.created_at.asc(), ChatMessageModel.id.asc())
            .limit(1)
        )
        first_answer = await self.session.scalar(asst_stmt)
        return first_user, first_answer
