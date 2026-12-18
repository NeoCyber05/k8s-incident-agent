"""Proposal and decision orchestration for the action control plane."""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Union

from pymongo.asynchronous.database import AsyncDatabase
AsyncSession = Any

from k8s_incident_agent.actions.domain import (
    ActionFailureCode,
    ActionProposalSource,
    ActionRequest,
    ActionState,
    TargetRef,
    canonical_fingerprint,
)
from k8s_incident_agent.actions.policy import APPROVE_SCOPE, ActionPolicy
from k8s_incident_agent.actions.registry import ActionNotRegistered, ActionRegistry, build_default_action_registry
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.actions.schemas import ActionPublicResponse
from k8s_incident_agent.actions.transitions import ActionTransitionRecorder
from k8s_incident_agent.platform_kernel.errors import NotFoundError


class PreconditionGateway:
    async def collect(self, action_name: str, target: TargetRef) -> dict[str, Any]:
        return {}


class ActionService:
    def __init__(
        self,
        session: Union[AsyncSession, AsyncDatabase],
        *,
        registry: ActionRegistry | None = None,
        policy: ActionPolicy | None = None,
        repository: ActionRepository | None = None,
        precondition_gateway: PreconditionGateway | None = None,
        actor_scopes: Iterable[str] | None = None,
        transition_recorder: ActionTransitionRecorder | None = None,
    ) -> None:
        self.session = session
        self.registry = registry or build_default_action_registry()
        self.policy = policy or ActionPolicy()
        if repository is not None:
            self.repository = repository
            if transition_recorder is not None:
                self.repository.transition_recorder = transition_recorder
        else:
            self.repository = ActionRepository(session, transition_recorder=transition_recorder)
        self.precondition_gateway = precondition_gateway or PreconditionGateway()
        self.actor_scopes = frozenset(actor_scopes or {APPROVE_SCOPE})

    async def propose(
        self,
        *,
        action_name: str,
        action_version: str,
        target: TargetRef,
        arguments: Mapping[str, Any],
        source: ActionProposalSource,
        reason: str = "proposed by operations assistant",
        source_correlation_ids: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
        expected_impact: str | None = None,
        blast_radius: str | None = None,
        planned_verification: str | None = None,
        rollback_guidance: str | None = None,
        preconditions: Mapping[str, Any] | None = None,
    ) -> ActionRequest:
        definition = self.registry.get(action_name, action_version)
        validated = definition.arguments_schema.model_validate(dict(arguments))
        canonical_arguments = validated.model_dump()
        all_preconditions = dict(
            await self.precondition_gateway.collect(definition.name, target)
        )
        if preconditions:
            all_preconditions.update(preconditions)
        request = ActionRequest.create(
            action_name=definition.name,
            action_version=definition.version,
            arguments=canonical_arguments,
            target=target,
            target_summary=f"{target.resource_kind}/{target.resource_name} in {target.namespace}",
            source=source,
            source_correlation_ids=dict(source_correlation_ids or {}),
            reason=reason,
            expected_impact=expected_impact or definition.risk_explanation,
            risk=definition.risk,
            blast_radius=blast_radius or f"{target.namespace}/{target.resource_name}",
            planned_verification=planned_verification
            or str(definition.verification.get("kind") or "observed_state"),
            rollback_guidance=rollback_guidance
            or (f"propose {definition.rollback_action}" if definition.rollback_action else "no automatic rollback"),
            idempotency_key=idempotency_key
            or f"{source.value}:{action_name}:{target.namespace}:{target.resource_name}",
            preconditions=all_preconditions,
        )
        decision = self.policy.evaluate(definition, target, self.actor_scopes)
        if not decision.allowed:
            request.transition_to(ActionState.POLICY_DENIED)
            request.failure_code = ActionFailureCode.POLICY_DENIED
        else:
            request.transition_to(ActionState.AWAITING_APPROVAL)
        return await self.repository.create(request)

    async def approve(
        self, request_id: str, *, fingerprint: str, actor_id: str, reason: str
    ) -> ActionRequest:
        return await self.repository.decide(
            request_id,
            decision="approved",
            fingerprint=fingerprint,
            actor_id=actor_id,
            reason=reason,
        )

    async def reject(
        self, request_id: str, *, fingerprint: str, actor_id: str, reason: str
    ) -> ActionRequest:
        return await self.repository.decide(
            request_id,
            decision="rejected",
            fingerprint=fingerprint,
            actor_id=actor_id,
            reason=reason,
        )

    async def cancel(self, request_id: str, *, actor_id: str, reason: str) -> ActionRequest:
        return await self.repository.cancel(request_id, actor_id=actor_id, reason=reason)

    async def get(self, request_id: str) -> ActionRequest:
        request = await self.repository.get(request_id)
        if request is None:
            raise NotFoundError(f"action request {request_id} not found")
        return request

    async def list(
        self, state: ActionState | None = None, limit: int = 100
    ) -> list[ActionRequest]:
        return await self.repository.list(state=state, limit=limit)

    def to_public(self, request: ActionRequest) -> ActionPublicResponse:
        return ActionPublicResponse.from_request(request)

    def fingerprint_for(
        self,
        action_name: str,
        action_version: str,
        target: TargetRef,
        arguments: Mapping[str, Any],
        preconditions: Mapping[str, Any],
    ) -> str:
        return canonical_fingerprint(action_name, action_version, target, arguments, preconditions)
