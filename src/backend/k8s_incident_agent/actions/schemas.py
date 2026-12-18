"""Public action DTOs. Classification and credential fields are omitted."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.actions.domain import ActionRequest, TargetRef


class ActionDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=3, max_length=512)


class ActionCancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=512)


class ActionPublicResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    action_name: str
    action_version: str
    state: str
    fingerprint: str
    target_summary: str
    cluster: str
    namespace: str
    resource_kind: str
    resource_name: str
    arguments: dict[str, Any]
    risk: str
    reason: str
    expected_impact: str
    blast_radius: str
    planned_verification: str
    rollback_guidance: str
    failure_code: str | None = None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime

    @classmethod
    def from_request(cls, request: ActionRequest) -> ActionPublicResponse:
        target: TargetRef = request.target
        return cls(
            id=request.id,
            action_name=request.action_name,
            action_version=request.action_version,
            state=request.state.value,
            fingerprint=request.fingerprint,
            target_summary=request.target_summary,
            cluster=target.cluster,
            namespace=target.namespace,
            resource_kind=target.resource_kind,
            resource_name=target.resource_name,
            arguments=dict(request.arguments),
            risk=request.risk.value,
            reason=request.reason,
            expected_impact=request.expected_impact,
            blast_radius=request.blast_radius,
            planned_verification=request.planned_verification,
            rollback_guidance=request.rollback_guidance,
            failure_code=request.failure_code.value if request.failure_code else None,
            created_at=request.created_at,
            updated_at=request.updated_at,
            expires_at=request.expires_at,
        )
