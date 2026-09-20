"""Authenticated public action endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.actions.domain import ActionState
from aiops_its.actions.repository import ActionConflictError
from aiops_its.actions.schemas import ActionCancelBody, ActionDecisionBody, ActionPublicResponse
from aiops_its.actions.service import ActionService
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session
from aiops_its.platform_kernel.errors import AuthenticationError
from aiops_its.platform_kernel.security import verify_bearer_token
from aiops_its.telegram_chat.action_integration import build_runtime_action_service


async def authenticate_actions_operator(authorization: str | None = Header(None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Missing or invalid Authorization header")
    token = authorization.split("Bearer ", 1)[1].strip()
    if not verify_bearer_token(token, settings.ACTIONS_OPERATOR_TOKEN):
        raise AuthenticationError("Invalid actions operator token")
    return "operator"


actions_router = APIRouter(
    prefix="/api/v1/actions",
    tags=["actions"],
    dependencies=[Depends(authenticate_actions_operator)],
)


def _service(session: AsyncSession) -> ActionService:
    return build_runtime_action_service(session)


@actions_router.get("", response_model=dict)
async def list_actions(
    status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    state = ActionState(status) if status else None
    items = await _service(session).list(state=state, limit=limit)
    return {"items": [ActionPublicResponse.from_request(item).model_dump(mode="json") for item in items]}


@actions_router.get("/{action_id}", response_model=ActionPublicResponse)
async def get_action(
    action_id: str, session: AsyncSession = Depends(get_db_session)
) -> ActionPublicResponse:
    request = await _service(session).get(action_id)
    return ActionPublicResponse.from_request(request)


@actions_router.post("/{action_id}/approve", response_model=ActionPublicResponse)
async def approve_action(
    action_id: str,
    body: ActionDecisionBody,
    actor_id: str = Depends(authenticate_actions_operator),
    session: AsyncSession = Depends(get_db_session),
) -> ActionPublicResponse:
    try:
        request = await _service(session).approve(
            action_id, fingerprint=body.fingerprint, actor_id=actor_id, reason=body.reason
        )
    except ActionConflictError:
        raise
    return ActionPublicResponse.from_request(request)


@actions_router.post("/{action_id}/reject", response_model=ActionPublicResponse)
async def reject_action(
    action_id: str,
    body: ActionDecisionBody,
    actor_id: str = Depends(authenticate_actions_operator),
    session: AsyncSession = Depends(get_db_session),
) -> ActionPublicResponse:
    request = await _service(session).reject(
        action_id, fingerprint=body.fingerprint, actor_id=actor_id, reason=body.reason
    )
    return ActionPublicResponse.from_request(request)


@actions_router.post("/{action_id}/cancel", response_model=ActionPublicResponse)
async def cancel_action(
    action_id: str,
    body: ActionCancelBody,
    actor_id: str = Depends(authenticate_actions_operator),
    session: AsyncSession = Depends(get_db_session),
) -> ActionPublicResponse:
    request = await _service(session).cancel(action_id, actor_id=actor_id, reason=body.reason)
    return ActionPublicResponse.from_request(request)
