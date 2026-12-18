"""Transactional repository for action requests, approvals, and executions."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence, Union

from pymongo import ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from k8s_incident_agent.platform_kernel.mongo import commit_unit, rollback_unit
IntegrityError = Exception
AsyncSession = Any
from k8s_incident_agent.actions.models import (
    ActionApprovalModel,
    ActionAuditModel,
    ActionExecutionModel,
    ActionRequestModel,
)

from k8s_incident_agent.actions.documents import (
    action_approval_to_document,
    action_audit_to_document,
    action_execution_to_document,
    action_request_to_document,
    document_to_action_approval,
    document_to_action_execution,
    document_to_action_request,
    ensure_utc,
)
from k8s_incident_agent.actions.domain import (
    ActionApproval,
    ActionExecution,
    ActionFailureCode,
    ActionRequest,
    ActionState,
    _jsonable,
)
from k8s_incident_agent.actions.schema import (
    ACTION_AUDIT_EVENTS_COLLECTION,
    ACTION_EXECUTIONS_COLLECTION,
    ACTION_REQUESTS_COLLECTION,
)
from k8s_incident_agent.actions.transitions import (
    ActionTransitionRecorder,
    NoopActionTransitionRecorder,
)
from k8s_incident_agent.platform_kernel.errors import ConflictError, NotFoundError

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
        session_or_db: Union[AsyncSession, AsyncDatabase],
        *,
        transition_recorder: ActionTransitionRecorder | None = None,
    ) -> None:
        if isinstance(session_or_db, AsyncDatabase):
            self.db: AsyncDatabase | None = session_or_db
            self.session: AsyncSession | None = None
            self._requests_col = self.db[ACTION_REQUESTS_COLLECTION]
            self._executions_col = self.db[ACTION_EXECUTIONS_COLLECTION]
            self._audits_col = self.db[ACTION_AUDIT_EVENTS_COLLECTION]
        else:
            self.session = session_or_db
            self.db = None
            self._requests_col = None
            self._executions_col = None
            self._audits_col = None

        self.transition_recorder: ActionTransitionRecorder = (
            transition_recorder or NoopActionTransitionRecorder()
        )

    async def create(
        self,
        request: ActionRequest,
        session: AsyncClientSession | None = None,
    ) -> ActionRequest:
        if self.db is not None:
            existing_doc = await self._requests_col.find_one(
                {"idempotency_key": request.idempotency_key}, session=session
            )
            if existing_doc is not None:
                if existing_doc.get("fingerprint") != request.fingerprint:
                    raise ActionConflictError(
                        "idempotency key already exists with a different fingerprint"
                    )
                domain = await self._to_domain_mongo(existing_doc)
                if self.transition_recorder:
                    await self.transition_recorder.record(self.db, domain)
                return domain

            doc = action_request_to_document(request)
            try:
                await self._requests_col.insert_one(doc, session=session)
            except DuplicateKeyError as exc:
                existing_doc = await self._requests_col.find_one(
                    {"idempotency_key": request.idempotency_key}, session=session
                )
                if existing_doc and existing_doc.get("fingerprint") != request.fingerprint:
                    raise ActionConflictError(
                        "idempotency key already exists with a different fingerprint"
                    ) from exc
                if existing_doc is not None:
                    domain = await self._to_domain_mongo(existing_doc)
                    if self.transition_recorder:
                        await self.transition_recorder.record(self.db, domain)
                    return domain
                raise

            audit_doc = action_audit_to_document(
                request_id=request.id,
                sequence=1,
                event_type="created",
                payload=_jsonable({"state": request.state.value, "id": request.id}),
                created_at=_utcnow(),
            )
            await self._audits_col.insert_one(audit_doc, session=session)
            if self.transition_recorder:
                await self.transition_recorder.record(self.db, request)
            return request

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
                await commit_unit(self.session)
            except Exception:
                await rollback_unit(self.session)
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
            await commit_unit(self.session)
        except Exception:
            await rollback_unit(self.session)
            raise
        return await self._to_domain(model)

    async def get(self, request_id: str) -> ActionRequest | None:
        if self.db is not None:
            doc = await self._requests_col.find_one({"_id": request_id})
            if doc is None:
                return None
            return await self._to_domain_mongo(doc)

        model = await self.session.get(ActionRequestModel, request_id)
        if model is None:
            return None
        return await self._to_domain(model)

    async def list(
        self, state: ActionState | None = None, limit: int = 100
    ) -> list[ActionRequest]:
        cap = min(max(limit, 0), 100)
        if self.db is not None:
            query: dict[str, Any] = {}
            if state is not None:
                query["state"] = state.value
            cursor = self._requests_col.find(query).sort("created_at", -1).limit(cap)
            results: list[ActionRequest] = []
            async for doc in cursor:
                results.append(await self._to_domain_mongo(doc))
            return results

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
        session: AsyncClientSession | None = None,
    ) -> ActionRequest:
        if self.db is not None:
            doc = await self._requests_col.find_one({"_id": request_id}, session=session)
            if doc is None:
                raise NotFoundError(f"action request {request_id} not found")
            if doc.get("fingerprint") != fingerprint:
                raise ActionConflictError("fingerprint mismatch")
            if doc.get("approval") is not None:
                raise ActionConflictError("approval already recorded")
            now = _utcnow()
            expires_at = ensure_utc(doc.get("expires_at"))
            if expires_at is not None and expires_at <= now:
                raise ActionConflictError("action request expired")
            if doc.get("state") != ActionState.AWAITING_APPROVAL.value:
                raise ActionConflictError("action request is not awaiting approval")
            if decision not in {"approved", "rejected"}:
                raise ActionConflictError("decision must be approved or rejected")

            target_state = (
                ActionState.APPROVED if decision == "approved" else ActionState.REJECTED
            )
            approval = ActionApproval(
                decision=decision,  # type: ignore[arg-type]
                operator_id=actor_id,
                approval_reason=reason if decision == "approved" else None,
                rejection_reason=reason if decision == "rejected" else None,
                decided_at=now,
                request_fingerprint=fingerprint,
                expires_at=ensure_utc(doc.get("expires_at")),
            )
            approval_doc = action_approval_to_document(request_id, approval)
            transition_item = {"state": target_state.value, "at": now}

            current_lock_version = int(doc.get("lock_version", 0))
            res = await self._requests_col.update_one(
                {
                    "_id": request_id,
                    "state": ActionState.AWAITING_APPROVAL.value,
                    "lock_version": current_lock_version,
                    "approval": None,
                },
                {
                    "$set": {
                        "state": target_state.value,
                        "approval": approval_doc,
                        "updated_at": now,
                    },
                    "$inc": {"lock_version": 1},
                    "$push": {"transitions": transition_item},
                },
                session=session,
            )
            if res.modified_count != 1:
                raise ActionConflictError("action request was modified concurrently or state changed")

            updated_doc = await self._requests_col.find_one({"_id": request_id}, session=session)
            domain = await self._to_domain_mongo(updated_doc)
            await self._append_audit_mongo(
                request_id,
                event_type=decision,
                payload={"actor_id": actor_id, "decision": decision, "state": domain.state.value},
                at=now,
                session=session,
            )
            if self.transition_recorder:
                await self.transition_recorder.record(self.db, domain)
            return domain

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
            await commit_unit(self.session)
        except Exception:
            await rollback_unit(self.session)
            raise
        return domain

    async def cancel(
        self,
        request_id: str,
        actor_id: str,
        reason: str,
        session: AsyncClientSession | None = None,
    ) -> ActionRequest:
        if self.db is not None:
            doc = await self._requests_col.find_one({"_id": request_id}, session=session)
            if doc is None:
                raise NotFoundError(f"action request {request_id} not found")
            if doc.get("state") not in {
                ActionState.AWAITING_APPROVAL.value,
                ActionState.APPROVED.value,
            }:
                raise ActionConflictError("action request cannot be cancelled")
            now = _utcnow()
            current_lock_version = int(doc.get("lock_version", 0))
            transition_item = {"state": ActionState.CANCELLED.value, "at": now}
            res = await self._requests_col.update_one(
                {
                    "_id": request_id,
                    "state": doc.get("state"),
                    "lock_version": current_lock_version,
                },
                {
                    "$set": {
                        "state": ActionState.CANCELLED.value,
                        "updated_at": now,
                    },
                    "$inc": {"lock_version": 1},
                    "$push": {"transitions": transition_item},
                },
                session=session,
            )
            if res.modified_count != 1:
                raise ActionConflictError("action request was modified concurrently")
            updated_doc = await self._requests_col.find_one({"_id": request_id}, session=session)
            domain = await self._to_domain_mongo(updated_doc)
            await self._append_audit_mongo(
                request_id,
                event_type="cancelled",
                payload={"actor_id": actor_id, "reason": reason, "state": domain.state.value},
                at=now,
                session=session,
            )
            if self.transition_recorder:
                await self.transition_recorder.record(self.db, domain)
            return domain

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
            await commit_unit(self.session)
        except Exception:
            await rollback_unit(self.session)
            raise
        return domain

    async def claim_next(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
        session: AsyncClientSession | None = None,
    ) -> ActionRequest | None:
        now = _utcnow()
        if self.db is not None:
            stale_before = now - timedelta(seconds=lease_seconds)
            filter_q = {
                "state": ActionState.APPROVED.value,
                "expires_at": {"$gt": now},
                "$or": [
                    {"claimed_at": None},
                    {"claimed_at": {"$lt": stale_before}},
                ],
            }
            doc = await self._requests_col.find_one_and_update(
                filter_q,
                {"$set": {"claimed_at": now}},
                sort=[("created_at", 1), ("_id", 1)],
                return_document=ReturnDocument.AFTER,
                session=session,
            )
            if doc is None:
                return None
            return await self._to_domain_mongo(doc)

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
        await commit_unit(self.session)
        return await self._to_domain(model)

    async def save(
        self,
        request: ActionRequest,
        session: AsyncClientSession | None = None,
    ) -> ActionRequest:
        if self.db is not None:
            doc = action_request_to_document(request)
            res = await self._requests_col.replace_one(
                {"_id": request.id}, doc, session=session
            )
            if res.matched_count == 0:
                raise NotFoundError(f"action request {request.id} not found")
            await self._append_audit_mongo(
                request.id,
                event_type=request.state.value,
                payload={"state": request.state.value, "lock_version": request.lock_version},
                at=_utcnow(),
                session=session,
            )
            if self.transition_recorder:
                await self.transition_recorder.record(self.db, request)
            return request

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
            await commit_unit(self.session)
        except Exception:
            await rollback_unit(self.session)
            raise
        return await self._to_domain(model)

    async def save_execution(
        self,
        request_id: str,
        execution: ActionExecution,
        session: AsyncClientSession | None = None,
    ) -> None:
        if self.db is not None:
            doc = action_execution_to_document(request_id, execution)
            try:
                await self._executions_col.insert_one(doc, session=session)
            except DuplicateKeyError as exc:
                raise ActionConflictError("execution attempt already exists") from exc
            return

        self.session.add(ActionExecutionModel.from_domain(request_id, execution))
        try:
            await commit_unit(self.session)
        except IntegrityError as exc:
            await rollback_unit(self.session)
            raise ActionConflictError("execution attempt already exists") from exc

    async def complete_execution(
        self,
        request_id: str,
        *,
        completed_at: datetime,
        evidence: Sequence[str],
        failure_code: ActionFailureCode | None,
        session: AsyncClientSession | None = None,
    ) -> None:
        """Record the verification outcome on the latest execution attempt."""
        if self.db is not None:
            latest = await self._executions_col.find_one(
                {"action_request_id": request_id},
                sort=[("attempt", -1)],
                session=session,
            )
            if latest is None:
                return
            await self._executions_col.update_one(
                {"_id": latest["_id"]},
                {
                    "$set": {
                        "completed_at": ensure_utc(completed_at),
                        "verification_evidence": [str(item)[:500] for item in evidence][:10],
                        "failure_code": failure_code.value if failure_code else None,
                    }
                },
                session=session,
            )
            return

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
        await commit_unit(self.session)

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

    async def _to_domain_mongo(self, doc: dict[str, Any]) -> ActionRequest:
        exec_doc = await self._executions_col.find_one(
            {"action_request_id": doc["_id"]},
            sort=[("attempt", -1)],
        )
        execution = document_to_action_execution(exec_doc) if exec_doc else None
        return document_to_action_request(doc, execution=execution)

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

    async def _append_audit_mongo(
        self,
        request_id: str,
        *,
        event_type: str,
        payload: dict[str, object],
        at: datetime,
        session: AsyncClientSession | None = None,
    ) -> None:
        last_audit = await self._audits_col.find_one(
            {"action_request_id": request_id},
            sort=[("sequence", -1)],
            session=session,
        )
        next_seq = int(last_audit["sequence"]) + 1 if last_audit else 1
        audit_doc = action_audit_to_document(
            request_id=request_id,
            sequence=next_seq,
            event_type=event_type,
            payload=payload,
            created_at=at,
        )
        await self._audits_col.insert_one(audit_doc, session=session)
