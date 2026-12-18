from typing import Any, Dict
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from k8s_incident_agent.alerts.schemas import WebhookIngestionResponse
from k8s_incident_agent.alerts.service import AlertService
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import AuthenticationError, DomainError
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from k8s_incident_agent.platform_kernel.security import verify_bearer_token

alerts_router = APIRouter(prefix="/api/v1", tags=["alerts"])

MAX_WEBHOOK_PAYLOAD_BYTES = 1024 * 1024  # 1 MiB


async def authenticate_webhook(authorization: str | None = Header(None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Missing or invalid Authorization header")

    token = authorization.split("Bearer ", 1)[1].strip()
    if not verify_bearer_token(token, settings.WEBHOOK_SECRET):
        raise AuthenticationError("Invalid webhook secret")


@alerts_router.post(
    "/webhooks/alertmanager",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WebhookIngestionResponse,
    dependencies=[Depends(authenticate_webhook)],
)
async def handle_alertmanager_webhook(
    request: Request,
) -> WebhookIngestionResponse:
    # Validate payload size
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_WEBHOOK_PAYLOAD_BYTES:
        raise DomainError(
            "Webhook payload exceeds 1 MiB limit",
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            error_type="https://errors.aiops.dev/payload-too-large",
        )

    body_bytes = await request.body()
    if len(body_bytes) > MAX_WEBHOOK_PAYLOAD_BYTES:
        raise DomainError(
            "Webhook payload exceeds 1 MiB limit",
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            error_type="https://errors.aiops.dev/payload-too-large",
        )

    try:
        payload: Dict[str, Any] = await request.json()
    except Exception:
        raise DomainError(
            "Malformed JSON payload",
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_type="https://errors.aiops.dev/malformed-json",
        )

    # Determine persistence backend: MongoDB
    if get_mongo_database in request.app.dependency_overrides:
        db = request.app.dependency_overrides[get_mongo_database]()
    elif getattr(request.app.state, "mongo_db", None) is not None:
        db = request.app.state.mongo_db
    else:
        db = get_mongo_database()
    service = AlertService(db)

    return await service.ingest_alertmanager_payload(payload)
