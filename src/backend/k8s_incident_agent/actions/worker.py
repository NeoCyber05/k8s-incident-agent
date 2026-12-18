"""Durable execute/verify worker for approved action requests."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.actions.domain import (
    ActionExecution,
    ActionFailureCode,
    ActionRequest,
    ActionState,
    canonical_fingerprint,
)
from k8s_incident_agent.actions.executors.base import ExecutorRejected, ExecutorRequest, ExecutorResult
from k8s_incident_agent.actions.policy import ActionPolicy
from k8s_incident_agent.actions.registry import ActionRegistry, build_default_action_registry
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.platform_kernel.mongo import open_db


@dataclass
class VerificationResult:
    conclusive: bool
    succeeded: bool
    evidence: list[str] = field(default_factory=list)


class ActionVerifier(Protocol):
    async def verify(
        self, request: ActionRequest, result: ExecutorResult
    ) -> VerificationResult: ...


class AlwaysInconclusiveVerifier:
    async def verify(
        self, request: ActionRequest, result: ExecutorResult
    ) -> VerificationResult:
        return VerificationResult(conclusive=False, succeeded=False, evidence=[])


class ObservedChangeVerifier:
    async def verify(
        self, request: ActionRequest, result: ExecutorResult
    ) -> VerificationResult:
        if not result.changed:
            return VerificationResult(conclusive=True, succeeded=False, evidence=[])
        evidence = [str(result.identity.get("name") or request.id)]
        return VerificationResult(conclusive=True, succeeded=True, evidence=evidence)


class RoutingVerifier:
    """Pick a verifier per action name; everything else uses ``default``."""

    def __init__(self, routes: Mapping[str, ActionVerifier], default: ActionVerifier) -> None:
        self.routes = dict(routes)
        self.default = default

    async def verify(self, request: ActionRequest, result: ExecutorResult) -> VerificationResult:
        return await self.routes.get(request.action_name, self.default).verify(request, result)


class ActionWorker:
    def __init__(
        self,
        session_factory: Any = None,
        *,
        runner: Any = None,
        registry: ActionRegistry | None = None,
        policy: ActionPolicy | None = None,
        verifier: ActionVerifier | None = None,
        worker_id: str = "action-worker",
        transition_recorder: ActionTransitionRecorder | None = None,
        db: AsyncDatabase | None = None,
    ) -> None:
        if db is None and isinstance(session_factory, AsyncDatabase):
            db = session_factory
        if db is None and session_factory is None:
            from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
            db = get_mongo_database()
        self.db = db
        self.session_factory = session_factory if db is None else None
        self.runner = runner
        self.registry = registry or build_default_action_registry()
        self.policy = policy or ActionPolicy()
        self.verifier = verifier or ObservedChangeVerifier()
        self.worker_id = worker_id
        self.transition_recorder = transition_recorder
        self._last_request: ActionRequest | None = None

    async def last_request(self) -> ActionRequest | None:
        return self._last_request

    async def run_once(self) -> bool:
        if self.db is not None:
            repo = ActionRepository(self.db, transition_recorder=self.transition_recorder)
            request = await repo.claim_next()
            if request is None:
                return False
            updated = await self._process(repo, request)
            self._last_request = updated
            return True

        async with open_db(self.session_factory) as session:
            repo = ActionRepository(session, transition_recorder=self.transition_recorder)
            request = await repo.claim_next()
            if request is None:
                return False
            updated = await self._process(repo, request)
            self._last_request = updated
            return True

    async def _process(self, repo: ActionRepository, request: ActionRequest) -> ActionRequest:
        now = datetime.now(timezone.utc)
        if request.execution is not None and request.state in {
            ActionState.EXECUTING,
            ActionState.VERIFYING,
            ActionState.SUCCEEDED,
            ActionState.FAILED,
            ActionState.INCONCLUSIVE,
        }:
            return request
        if request.expires_at <= now:
            request.transition_to(ActionState.EXPIRED, now=now)
            request.failure_code = ActionFailureCode.APPROVAL_EXPIRED
            return await repo.save(request)

        computed = canonical_fingerprint(
            request.action_name,
            request.action_version,
            request.target,
            request.arguments,
            request.preconditions,
        )
        if computed != request.fingerprint or (
            request.approval is not None
            and request.approval.request_fingerprint != request.fingerprint
        ):
            request.transition_to(ActionState.EXECUTING, now=now)
            request.failure_code = ActionFailureCode.PAYLOAD_CHANGED
            request.transition_to(ActionState.FAILED, now=now)
            return await repo.save(request)

        try:
            definition = self.registry.get(request.action_name, request.action_version)
        except Exception:
            request.transition_to(ActionState.EXECUTING, now=now)
            request.failure_code = ActionFailureCode.EXECUTION_FAILED
            request.transition_to(ActionState.FAILED, now=now)
            return await repo.save(request)

        decision = self.policy.evaluate(
            definition, request.target, {definition.required_authorization_scope}
        )
        if not decision.allowed:
            request.transition_to(ActionState.EXECUTING, now=now)
            request.failure_code = ActionFailureCode.POLICY_DENIED
            request.transition_to(ActionState.FAILED, now=now)
            return await repo.save(request)

        request.transition_to(ActionState.EXECUTING, now=now)
        request = await repo.save(request)
        execution = ActionExecution(
            attempts=1,
            claimed_at=request.claimed_at,
            lease_expires_at=(request.claimed_at or now) + timedelta(seconds=60),
            worker_id=self.worker_id,
            executor=definition.executor_kind,
            started_at=now,
            redacted_output={},
        )
        try:
            await repo.save_execution(request.id, execution)
        except Exception:
            loaded = await repo.get(request.id)
            return loaded or request

        try:
            result = await self.runner.execute(
                ExecutorRequest(
                    action_name=request.action_name,
                    action_version=request.action_version,
                    target=request.target,
                    arguments=request.arguments,
                    preconditions=request.preconditions,
                )
            )
        except ExecutorRejected:
            request.failure_code = ActionFailureCode.EXECUTION_FAILED
            request.transition_to(ActionState.FAILED, now=datetime.now(timezone.utc))
            request.claimed_at = None
            return await repo.save(request)
        except Exception:
            request.failure_code = ActionFailureCode.EXECUTOR_UNAVAILABLE
            request.transition_to(ActionState.FAILED, now=datetime.now(timezone.utc))
            request.claimed_at = None
            return await repo.save(request)

        request.transition_to(ActionState.VERIFYING, now=datetime.now(timezone.utc))
        request = await repo.save(request)
        verification = await self.verifier.verify(request, result)
        if not verification.conclusive:
            request.transition_to(ActionState.INCONCLUSIVE)
        elif verification.succeeded:
            request.transition_to(ActionState.SUCCEEDED)
        else:
            request.failure_code = ActionFailureCode.VERIFICATION_FAILED
            request.transition_to(ActionState.FAILED)
        await repo.complete_execution(
            request.id,
            completed_at=datetime.now(timezone.utc),
            evidence=verification.evidence,
            failure_code=request.failure_code,
        )
        request.claimed_at = None
        return await repo.save(request)
