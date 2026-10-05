"""Transactional repository for action requests, approvals, and executions."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.actions.domain import (
    ActionApproval,
    ActionExecution,
    ActionFailureCode,
    ActionRequest,
    ActionState,
    _jsonable,
)
from aiops_its.actions.models import (
    ActionApprovalModel,
    ActionAuditModel,
    ActionExecutionModel,
    ActionRequestModel,
)
from aiops_its.actions.transitions import (
    ActionTransitionRecorder,
    NoopActionTransitionRecorder,
)
from aiops_its.platform_kernel.errors import ConflictError, NotFoundError


DEFAULT_CLAIM_LEASE_SECONDS = 60


class ActionConflictError(ConflictError):
    def __init__(self, message: str = "Action request conflict") -> None:
        super().__init__(message)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ActionRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        transition_recorder: ActionTransitionRecorder | None = None,
    ) -> None:
        self.session = session
        self.transition_recorder: ActionTransitionRecorder = (
            transition_recorder or NoopActionTransitionRecorder()
        )

    async def create(self, request: ActionRequest) -> ActionRequest:
        existing = await self.session.scalar(
            select(ActionRequestModel).where(
                ActionRequestModel.idempotency_key == request.idempotency_key
            )
        )
        if existing is not None:
            if existing.fingerprint != request.fingerprint:
                raise ActionConflictError(
                    "idempotency key already exists with a different fingerprint"
                )
            domain = await self._to_domain(existing)
            try:
                await self.transition_recorder.record(self.session, domain)
                await self.session.commit()
            except Exception:
                await self.session.rollback()
                raise
            return domain
        model = ActionRequestModel.from_domain(request)
        self.session.add(model)
        self.session.add(
            ActionAuditModel(
                action_request_id=request.id,
                sequence=1,
                event_type="created",
                payload=_jsonable({"state": request.state.value, "id": request.id}),
                created_at=_utcnow(),
            )
        )
        try:
            await self.transition_recorder.record(self.session, request)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return await self._to_domain(model)

    async def get(self, request_id: str) -> ActionRequest | None:
        model = await self.session.get(ActionRequestModel, request_id)
        if model is None:
            return None
        return await self._to_domain(model)

    async def list(
        self, state: ActionState | None = None, limit: int = 100
    ) -> list[ActionRequest]:
        cap = min(max(limit, 0), 100)
        statement = select(ActionRequestModel)
        if state is not None:
            statement = statement.where(ActionRequestModel.state == state.value)
        statement = statement.order_by(ActionRequestModel.created_at.desc()).limit(cap)
        models = (await self.session.scalars(statement)).all()
        return [await self._to_domain(model) for model in models]

    async def decide(
        self,
        request_id: str,
        decision: str,
        fingerprint: str,
        actor_id: str,
        reason: str,
    ) -> ActionRequest:
        model = await self._lock_request(request_id)
        if model.fingerprint != fingerprint:
            raise ActionConflictError("fingerprint mismatch")
        existing_approval = await self.session.get(ActionApprovalModel, model.id)
        if existing_approval is not None:
            raise ActionConflictError("approval already recorded")
        now = _utcnow()
        expires_at = _as_utc(model.expires_at)
        if expires_at is not None and expires_at <= now:
            raise ActionConflictError("action request expired")
        if model.state != ActionState.AWAITING_APPROVAL.value:
            raise ActionConflictError("action request is not awaiting approval")
        if decision not in {"approved", "rejected"}:
            raise ActionConflictError("decision must be approved or rejected")
        domain = await self._to_domain(model)
        target_state = (
            ActionState.APPROVED if decision == "approved" else ActionState.REJECTED
        )
        domain.transition_to(target_state, now=now)
        approval = ActionApproval(
            decision=decision,  # type: ignore[arg-type]
            operator_id=actor_id,
            approval_reason=reason if decision == "approved" else None,
            rejection_reason=reason if decision == "rejected" else None,
            decided_at=now,
            request_fingerprint=fingerprint,
            expires_at=domain.expires_at,
        )
        domain.approval = approval
        model.update_from_domain(domain)
        self.session.add(ActionApprovalModel.from_domain(domain.id, approval))
        await self._append_audit(
            domain.id,
            event_type=decision,
            payload={"actor_id": actor_id, "decision": decision, "state": domain.state.value},
            at=now,
        )
        try:
            await self.transition_recorder.record(self.session, domain)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return domain

    async def cancel(self, request_id: str, actor_id: str, reason: str) -> ActionRequest:
        model = await self._lock_request(request_id)
        if model.state not in {
            ActionState.AWAITING_APPROVAL.value,
            ActionState.APPROVED.value,
        }:
            raise ActionConflictError("action request cannot be cancelled")
        now = _utcnow()
        domain = await self._to_domain(model)
        domain.transition_to(ActionState.CANCELLED, now=now)
        model.update_from_domain(domain)
        await self._append_audit(
            domain.id,
            event_type="cancelled",
            payload={"actor_id": actor_id, "reason": reason, "state": domain.state.value},
            at=now,
        )
        try:
            await self.transition_recorder.record(self.session, domain)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return domain

    async def claim_next(
        self, lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS
    ) -> ActionRequest | None:
        now = _utcnow()
        stale_before = now - timedelta(seconds=lease_seconds)
        statement = (
            select(ActionRequestModel)
            .where(
                ActionRequestModel.state == ActionState.APPROVED.value,
                ActionRequestModel.expires_at > now,
                or_(
                    ActionRequestModel.claimed_at.is_(None),
                    ActionRequestModel.claimed_at < stale_before,
                ),
            )
            .order_by(ActionRequestModel.created_at, ActionRequestModel.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        model = (await self.session.execute(statement)).scalar_one_or_none()
        if model is None:
            return None
        model.claimed_at = now
        await self.session.commit()
        return await self._to_domain(model)

    async def save(self, request: ActionRequest) -> ActionRequest:
        model = await self._lock_request(request.id)
        model.update_from_domain(request)
        await self._append_audit(
            request.id,
            event_type=request.state.value,
            payload={"state": request.state.value, "lock_version": request.lock_version},
            at=_utcnow(),
        )
        try:
            await self.transition_recorder.record(self.session, request)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return await self._to_domain(model)

    async def save_execution(self, request_id: str, execution: ActionExecution) -> None:
        self.session.add(ActionExecutionModel.from_domain(request_id, execution))
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ActionConflictError("execution attempt already exists") from exc

    async def complete_execution(
        self,
        request_id: str,
        *,
        completed_at: datetime,
        evidence: Sequence[str],
        failure_code: ActionFailureCode | None,
    ) -> None:
        """Record the verification outcome on the latest execution attempt."""
        model = await self.session.scalar(
            select(ActionExecutionModel)
            .where(ActionExecutionModel.action_request_id == request_id)
            .order_by(ActionExecutionModel.attempt.desc())
            .limit(1)
        )
        if model is None:
            return
        model.completed_at = completed_at
        model.verification_evidence = [str(item)[:500] for item in evidence][:10]
        model.failure_code = failure_code.value if failure_code else None
        await self.session.commit()

    async def _lock_request(self, request_id: str) -> ActionRequestModel:
        statement = (
            select(ActionRequestModel)
            .where(ActionRequestModel.id == request_id)
            .with_for_update()
        )
        model = (await self.session.execute(statement)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(f"action request {request_id} not found")
        return model

    async def _to_domain(self, model: ActionRequestModel) -> ActionRequest:
        approval_model = await self.session.get(ActionApprovalModel, model.id)
        execution_model = await self.session.scalar(
            select(ActionExecutionModel)
            .where(ActionExecutionModel.action_request_id == model.id)
            .order_by(ActionExecutionModel.attempt.desc())
            .limit(1)
        )
        return model.to_domain(
            approval=approval_model.to_domain() if approval_model else None,
            execution=execution_model.to_domain() if execution_model else None,
        )

    async def _append_audit(
        self,
        request_id: str,
        *,
        event_type: str,
        payload: dict[str, object],
        at: datetime,
    ) -> None:
        current = await self.session.scalar(
            select(func.max(ActionAuditModel.sequence)).where(
                ActionAuditModel.action_request_id == request_id
            )
        )
        self.session.add(
            ActionAuditModel(
                action_request_id=request_id,
                sequence=int(current or 0) + 1,
                event_type=event_type,
                payload=_jsonable(payload),
                created_at=at,
            )
        )
