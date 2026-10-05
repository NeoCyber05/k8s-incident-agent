"""Bounded session and scope context builder for chat execution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.agent.chat.graph import is_its_request
from aiops_its.agent.tools import (
    ToolRegistry,
    build_system_tool_registry,
    build_target_tool_registry,
)
from aiops_its.chat_sessions.domain import (
    ChatSession,
    ScopeType,
    SessionKind,
    SessionScope,
)
from aiops_its.chat_sessions.persistence import IncidentAlertModel
from aiops_its.chat_sessions.repository import IncidentRepository
from aiops_its.platform_kernel.config import settings
from aiops_its.rca.repository import RcaRepository
from aiops_its.targets.models import OperationalTargetContext
from aiops_its.targets.resolver import OperationalTargetResolver


@dataclass(frozen=True)
class ResolvedSessionContext:
    system_context: str
    target_context: OperationalTargetContext | None
    tool_registry: ToolRegistry


class SessionContextBuilder:
    """Builds bounded context and scopes tools according to session kind and scope."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        target_resolver: Optional[OperationalTargetResolver] = None,
        lab_catalog: Optional[Any] = None,
        runbooks_dir: Optional[Path] = None,
        alert_client: Optional[Any] = None,
        runner_client: Optional[Any] = None,
    ) -> None:
        self.session_factory = session_factory
        self.target_resolver = target_resolver
        self.lab_catalog = lab_catalog
        self.runbooks_dir = runbooks_dir
        self.alert_client = alert_client
        self.runner_client = runner_client

    async def _resolve_exact_target(
        self, session: ChatSession, message: str
    ) -> OperationalTargetContext | None:
        scope = session.scope
        if scope.type is ScopeType.TARGET and scope.target_id:
            if self.target_resolver is not None:
                try:
                    return await self.target_resolver.resolve(scope.target_id)
                except Exception:
                    return None
            return None

        if scope.type is ScopeType.SYSTEM:
            if self.target_resolver is not None:
                try:
                    targets = await self.target_resolver.list_targets()
                    msg_lower = message.lower()
                    for target in targets:
                        if target.target_id.lower() in msg_lower:
                            return await self.target_resolver.resolve(target.target_id)
                except Exception:
                    return None
            return None

        return None

    async def _bounded_context(self, session: ChatSession) -> str:
        if session.kind is SessionKind.INCIDENT and session.incident_id is not None:
            async with self.session_factory() as db:
                inc_repo = IncidentRepository(db)
                incident = await inc_repo.get(session.incident_id)
                if incident is None:
                    return f"Incident Context: Incident {session.incident_id}"

                alerts_stmt = select(IncidentAlertModel).where(
                    IncidentAlertModel.incident_id == incident.id
                )
                linked_alerts = (await db.scalars(alerts_stmt)).all()
                alert_ids = [a.alert_id for a in linked_alerts]

                latest_report_summary = ""
                if alert_ids:
                    rca_repo = RcaRepository(db)
                    for a_id in alert_ids:
                        run = await rca_repo.get_latest_run_for_alert(a_id)
                        if run and run.report:
                            latest_report_summary = f"RCA report {run.report.id}: {run.report.summary}"
                            break

                lines = [
                    f"# Incident: {incident.title}",
                    f"- ID: {incident.id}",
                    f"- Status: {incident.status.value}",
                    f"- Target: {incident.primary_target_id or 'none'}",
                    f"- Opened: {incident.opened_at.isoformat() if incident.opened_at else 'unknown'}",
                    f"- Linked alerts: {len(linked_alerts)}",
                ]
                if latest_report_summary:
                    lines.append(f"- Investigation: {latest_report_summary}")
                if incident.recovery_started_at:
                    # This is the moment every linked alert resolved, not a remediation action.
                    lines.append(
                        f"- All linked alerts resolved at {incident.recovery_started_at.isoformat()}; "
                        "the incident closes automatically after a grace period. "
                        "No remediation was performed by this assistant."
                    )
                return "\n".join(lines)

        if session.scope.type is ScopeType.TARGET:
            return (
                f"Operational Target Scope: {session.scope.target_id}. "
                "In-depth telemetry, logs, and remediation proposals apply to this target."
            )

        if session.scope.type is ScopeType.LAB_SCENARIO:
            return (
                f"AIOpsLab Scenario Scope: suite '{session.scope.suite_id}', "
                f"scenario '{session.scope.scenario_id}'."
            )

        return (
            "System Scope: Overview across all configured targets and active alerts. "
            "Use discovery tools to inspect health or specify a target for deep diagnostics."
        )

    async def build(
        self,
        session: ChatSession,
        message: str,
        action_service: Any | None = None,
    ) -> ResolvedSessionContext:
        target = await self._resolve_exact_target(session, message)
        if target is not None and settings.ITS_MODULE_ENABLED and is_its_request(message):
            # Field devices are not operational targets: a target-scoped registry has
            # no ITS tools, so answer field questions from system scope instead.
            target = None
        registry = (
            build_target_tool_registry(
                target,
                session_factory=self.session_factory,
                action_service=action_service,
                target_resolver=self.target_resolver,
                runner_client=self.runner_client,
                alert_client=self.alert_client,
                runbooks_dir=self.runbooks_dir,
            )
            if target is not None
            else build_system_tool_registry(
                session_factory=self.session_factory,
                target_resolver=self.target_resolver,
                runbooks_dir=self.runbooks_dir,
                alert_client=self.alert_client,
                action_service=action_service,
            )
        )
        return ResolvedSessionContext(
            system_context=await self._bounded_context(session),
            target_context=target,
            tool_registry=registry,
        )
