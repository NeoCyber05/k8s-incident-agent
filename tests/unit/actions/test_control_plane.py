"""Unit tests for ActionControlPlane approval gate."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from pydantic import AnyHttpUrl
import pytest

from k8s_incident_agent.actions.control_plane import (
    ActionControlPlane,
    InvalidTokenError,
    ProposalExpiredError,
    ProposalNotApprovedError,
    TargetGenerationMismatchError,
    TokenAlreadyUsedError,
)
from k8s_incident_agent.targets.models import OperationalTargetContext


@pytest.fixture
def target_context() -> OperationalTargetContext:
    return OperationalTargetContext(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        cluster="kind-kind",
        namespace="test-hotel-reservation",
        frontend_url=AnyHttpUrl("http://127.0.0.1:32010"),
        telemetry_source_id="aiopslab-cluster",
        service_ids=("frontend",),
        observed_state="READY",
        observed_at=datetime.now(timezone.utc),
        target_generation="generation-100",
        allowed_operations=frozenset({"inspect", "start_scenario", "recover"}),
    )


@pytest.mark.asyncio
async def test_control_plane_propose_and_approve_cycle(target_context):
    cp = ActionControlPlane()
    proposal = cp.propose(
        action_name="scale_workload",
        target_context=target_context,
        arguments={"workload": "frontend", "replicas": 5},
        reason="Scale for peak load",
    )

    assert proposal.state == "pending_approval"
    assert proposal.fingerprint is not None
    assert proposal.token is not None
    assert (proposal.expires_at - proposal.created_at).total_seconds() == 600

    # Must fail execution before approval
    with pytest.raises(ProposalNotApprovedError):
        await cp.execute(proposal.proposal_id, proposal.token, "generation-100")

    # Approve with valid token
    approved = cp.approve(proposal.proposal_id, proposal.token)
    assert approved.state == "approved"

    # Execute successfully with matching generation
    mock_executor = AsyncMock(return_value={"result": "scaled"})
    result = await cp.execute(
        proposal.proposal_id,
        proposal.token,
        "generation-100",
        executor_fn=mock_executor,
    )
    assert result == {"result": "scaled"}
    assert proposal.state == "succeeded"
    assert proposal.token_used is True

    # Re-executing or re-approving must fail (single-use token)
    with pytest.raises(TokenAlreadyUsedError):
        await cp.execute(proposal.proposal_id, proposal.token, "generation-100")


@pytest.mark.asyncio
async def test_control_plane_rejects_mismatched_target_generation(target_context):
    cp = ActionControlPlane()
    proposal = cp.propose(
        action_name="recover",
        target_context=target_context,
        arguments={},
    )
    cp.approve(proposal.proposal_id, proposal.token)

    # Generation changed from generation-100 to generation-101
    with pytest.raises(TargetGenerationMismatchError):
        await cp.execute(
            proposal.proposal_id,
            proposal.token,
            current_target_generation="generation-101",
        )
    assert proposal.state == "failed"


@pytest.mark.asyncio
async def test_control_plane_rejects_expired_proposal(target_context):
    cp = ActionControlPlane()
    proposal = cp.propose(
        action_name="scale_workload",
        target_context=target_context,
        arguments={"workload": "frontend", "replicas": 2},
    )
    # Fast forward past 600s TTL
    proposal.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    with pytest.raises(ProposalExpiredError):
        cp.approve(proposal.proposal_id, proposal.token)


@pytest.mark.asyncio
async def test_control_plane_invalid_token(target_context):
    cp = ActionControlPlane()
    proposal = cp.propose(
        action_name="scale_workload",
        target_context=target_context,
        arguments={},
    )

    with pytest.raises(InvalidTokenError):
        cp.approve(proposal.proposal_id, "wrong-token")
