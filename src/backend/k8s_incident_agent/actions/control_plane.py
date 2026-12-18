"""Action Control Plane approval gate for mutation proposals."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
from typing import Any, Callable, Coroutine

from k8s_incident_agent.targets.models import OperationalTargetContext


APPROVAL_TTL_SECONDS = 600


class ActionControlPlaneError(RuntimeError):
    """Base error for Action Control Plane operations."""


class ProposalNotFoundError(ActionControlPlaneError):
    """The requested action proposal was not found."""


class ProposalExpiredError(ActionControlPlaneError):
    """The action proposal has expired (exceeded 600s TTL)."""


class InvalidTokenError(ActionControlPlaneError):
    """The approval token is invalid or does not match."""


class TokenAlreadyUsedError(ActionControlPlaneError):
    """The approval token has already been consumed (single-use violation)."""


class TargetGenerationMismatchError(ActionControlPlaneError):
    """The target generation has changed since the action proposal was created."""


class ProposalNotApprovedError(ActionControlPlaneError):
    """The proposal has not been approved yet."""


@dataclass
class ActionProposal:
    proposal_id: str
    action_name: str
    target_id: str
    target_generation: str
    cluster: str
    namespace: str
    arguments: dict[str, Any]
    fingerprint: str
    token: str
    reason: str
    state: str = "pending_approval"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc) + timedelta(seconds=APPROVAL_TTL_SECONDS)
    )
    executed_at: datetime | None = None
    token_used: bool = False

    def is_expired(self, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        return current > self.expires_at


def compute_action_fingerprint(
    action_name: str,
    target_id: str,
    target_generation: str,
    arguments: dict[str, Any],
) -> str:
    payload = {
        "action_name": action_name,
        "target_id": target_id,
        "target_generation": target_generation,
        "arguments": arguments,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ActionControlPlane:
    """In-memory or persistent Action Control Plane approval gate."""

    def __init__(self) -> None:
        self._proposals: dict[str, ActionProposal] = {}
        self._tokens_to_id: dict[str, str] = {}

    def propose(
        self,
        action_name: str,
        target_context: OperationalTargetContext,
        arguments: dict[str, Any],
        reason: str = "Proposed via operational assistant",
    ) -> ActionProposal:
        """Create a proposal-only action request with encrypted/secure token and fingerprint."""
        proposal_id = f"act_{secrets.token_hex(8)}"
        token = secrets.token_urlsafe(32)
        fingerprint = compute_action_fingerprint(
            action_name=action_name,
            target_id=target_context.target_id,
            target_generation=target_context.target_generation,
            arguments=arguments,
        )

        now = datetime.now(timezone.utc)
        proposal = ActionProposal(
            proposal_id=proposal_id,
            action_name=action_name,
            target_id=target_context.target_id,
            target_generation=target_context.target_generation,
            cluster=target_context.cluster,
            namespace=target_context.namespace,
            arguments=dict(arguments),
            fingerprint=fingerprint,
            token=token,
            reason=reason,
            state="pending_approval",
            created_at=now,
            expires_at=now + timedelta(seconds=APPROVAL_TTL_SECONDS),
        )

        self._proposals[proposal_id] = proposal
        self._tokens_to_id[token] = proposal_id
        return proposal

    def get(self, proposal_id: str) -> ActionProposal:
        proposal = self._proposals.get(proposal_id)
        if proposal is None:
            raise ProposalNotFoundError(f"Proposal '{proposal_id}' not found")
        return proposal

    def approve(self, proposal_id: str, token: str) -> ActionProposal:
        """Approve a pending action proposal with its token."""
        proposal = self.get(proposal_id)
        if proposal.is_expired():
            proposal.state = "expired"
            raise ProposalExpiredError(f"Proposal '{proposal_id}' has expired")
        if proposal.token_used:
            raise TokenAlreadyUsedError(f"Token for proposal '{proposal_id}' has already been used")
        if not secrets.compare_digest(proposal.token, token):
            raise InvalidTokenError("Invalid approval token")

        proposal.state = "approved"
        return proposal

    def reject(self, proposal_id: str, token: str, reason: str = "") -> ActionProposal:
        """Reject an action proposal."""
        proposal = self.get(proposal_id)
        if proposal.token_used:
            raise TokenAlreadyUsedError("Token has already been used")
        if not secrets.compare_digest(proposal.token, token):
            raise InvalidTokenError("Invalid approval token")

        proposal.state = "rejected"
        return proposal

    async def execute(
        self,
        proposal_id: str,
        token: str,
        current_target_generation: str,
        executor_fn: Callable[..., Coroutine[Any, Any, Any]] | None = None,
        *executor_args: Any,
        **executor_kwargs: Any,
    ) -> Any:
        """Execute an approved proposal after revalidating target_generation and single-use token."""
        proposal = self.get(proposal_id)
        if proposal.is_expired():
            proposal.state = "expired"
            raise ProposalExpiredError(f"Proposal '{proposal_id}' has expired")
        if proposal.token_used:
            raise TokenAlreadyUsedError(f"Token for proposal '{proposal_id}' was already consumed")
        if not secrets.compare_digest(proposal.token, token):
            raise InvalidTokenError("Invalid execution token")
        if proposal.state != "approved":
            raise ProposalNotApprovedError(f"Proposal '{proposal_id}' is in state '{proposal.state}', must be approved")

        # Revalidate target generation
        if proposal.target_generation != current_target_generation:
            proposal.state = "failed"
            raise TargetGenerationMismatchError(
                f"Target generation mismatch: expected {proposal.target_generation}, current is {current_target_generation}"
            )

        # Single-use consumption: mark token used and remove lookup
        proposal.token_used = True
        self._tokens_to_id.pop(token, None)
        proposal.state = "executing"
        now = datetime.now(timezone.utc)

        result = None
        if executor_fn is not None:
            try:
                result = await executor_fn(*executor_args, **executor_kwargs)
                proposal.state = "succeeded"
                proposal.executed_at = now
            except Exception as exc:
                proposal.state = "failed"
                raise ActionControlPlaneError(f"Executor failed: {exc}") from exc
        else:
            proposal.state = "succeeded"
            proposal.executed_at = now
            result = {"status": "succeeded", "proposal_id": proposal_id}

        return result
