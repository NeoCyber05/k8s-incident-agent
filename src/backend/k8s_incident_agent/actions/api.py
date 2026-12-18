from typing import Union

from fastapi import APIRouter, Depends, Header, Query, Request
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.actions.domain import ActionState
from k8s_incident_agent.actions.repository import ActionConflictError
from k8s_incident_agent.actions.schemas import ActionCancelBody, ActionDecisionBody, ActionPublicResponse
from k8s_incident_agent.actions.service import ActionService
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import AuthenticationError
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from k8s_incident_agent.platform_kernel.security import verify_bearer_token
from k8s_incident_agent.telegram_chat.action_integration import build_runtime_action_service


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


def _resolve_backend(request: Request) -> AsyncDatabase:
    if get_mongo_database in request.app.dependency_overrides:
        return request.app.dependency_overrides[get_mongo_database]()
    if getattr(request.app.state, "mongo_db", None) is not None:
        return request.app.state.mongo_db
    return get_mongo_database()


def _service(target: AsyncDatabase) -> ActionService:
    return build_runtime_action_service(target)


@actions_router.get("", response_model=dict)
async def list_actions(
    request: Request,
    status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=100),
) -> dict:
    backend = _resolve_backend(request)
    state = ActionState(status) if status else None
    items = await _service(backend).list(state=state, limit=limit)
    return {"items": [ActionPublicResponse.from_request(item).model_dump(mode="json") for item in items]}


@actions_router.get("/{action_id}", response_model=ActionPublicResponse)
async def get_action(
    action_id: str,
    request: Request,
) -> ActionPublicResponse:
    backend = _resolve_backend(request)
    res = await _service(backend).get(action_id)
    return ActionPublicResponse.from_request(res)


@actions_router.post("/{action_id}/approve", response_model=ActionPublicResponse)
async def approve_action(
    action_id: str,
    body: ActionDecisionBody,
    request: Request,
    actor_id: str = Depends(authenticate_actions_operator),
) -> ActionPublicResponse:
    backend = _resolve_backend(request)
    try:
        res = await _service(backend).approve(
            action_id, fingerprint=body.fingerprint, actor_id=actor_id, reason=body.reason
        )
    except ActionConflictError:
        raise
    return ActionPublicResponse.from_request(res)


@actions_router.post("/{action_id}/reject", response_model=ActionPublicResponse)
async def reject_action(
    action_id: str,
    body: ActionDecisionBody,
    request: Request,
    actor_id: str = Depends(authenticate_actions_operator),
) -> ActionPublicResponse:
    backend = _resolve_backend(request)
    res = await _service(backend).reject(
        action_id, fingerprint=body.fingerprint, actor_id=actor_id, reason=body.reason
    )
    return ActionPublicResponse.from_request(res)


@actions_router.post("/{action_id}/cancel", response_model=ActionPublicResponse)
async def cancel_action(
    action_id: str,
    body: ActionCancelBody,
    request: Request,
    actor_id: str = Depends(authenticate_actions_operator),
) -> ActionPublicResponse:
    backend = _resolve_backend(request)
    res = await _service(backend).cancel(action_id, actor_id=actor_id, reason=body.reason)
    return ActionPublicResponse.from_request(res)
