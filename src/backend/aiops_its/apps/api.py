from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.alerts.api import alerts_router
from aiops_its.agent.chat.api import chat_router
from aiops_its.agent.chat.service import ChatRunService
from aiops_its.apps.demo_api import demo_router
from aiops_its.bff.api import bff_router
from aiops_its.bff.sse import LiveEventRelay, sse_broadcaster
from aiops_its.lab.api import lab_router
from aiops_its.lab.runner import load_configured_lab_catalog
from aiops_its.lab.application_catalog import load_configured_application_catalog
from aiops_its.integrations.api import integrations_router
from aiops_its.platform_kernel import live_events
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session, get_session_factory
from aiops_its.platform_kernel.errors import AuthenticationError, DomainError
from aiops_its.platform_kernel.metrics import setup_metrics
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.telegram_chat.api import telegram_chat_router
from aiops_its.actions.api import actions_router
from aiops_its.targets.api import targets_router
from aiops_its.chat_sessions.api import chat_sessions_router
from aiops_its.chat_sessions.incident_api import incidents_router
from aiops_its.its.api import its_router
from aiops_its.its.inventory.api import inventory_router
from aiops_its.llm.api import llm_router
from aiops_its.chat_sessions.context import SessionContextBuilder
from aiops_its.chat_sessions.service import SessionChatService

logger = get_logger("aiops_its.api")


def create_app(session_factory: async_sessionmaker[AsyncSession] | None = None) -> FastAPI:
    # In-process fallback (SQLite/tests); PostgreSQL events arrive through the relay.
    live_events.set_local_dispatch(sse_broadcaster.publish_nowait)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        relay: LiveEventRelay | None = None
        if session_factory is None and settings.DATABASE_URL.startswith("postgresql"):
            relay = LiveEventRelay(sse_broadcaster)
            try:
                await relay.start()
            except Exception as exc:  # live UI is best-effort; the API must still boot
                logger.warning(f"live_event_relay_unavailable: {exc}")
                relay = None
        yield
        if relay is not None:
            await relay.stop()

    app = FastAPI(
        title="aiops-its API",
        version="0.1.0",
        description="aiops-its AIOps Core Management and Ingestion API",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.lab_catalog = load_configured_lab_catalog()
    app.state.application_catalog = load_configured_application_catalog()
    from aiops_its.targets.resolver import OperationalTargetResolver
    app.state.target_resolver = OperationalTargetResolver(catalog=app.state.application_catalog)
    factory = session_factory or get_session_factory()
    app.state.chat_run_service = ChatRunService(
        session_factory=factory
    )
    app.state.session_context_builder = SessionContextBuilder(
        factory,
        target_resolver=getattr(app.state, "target_resolver", None),
        lab_catalog=getattr(app.state, "lab_catalog", None),
    )
    app.state.session_chat_service = SessionChatService(
        factory,
        app.state.session_context_builder,
    )

    if session_factory is not None:
        async def override_get_db_session():
            async with session_factory() as session:
                try:
                    yield session
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db_session] = override_get_db_session

    @app.exception_handler(AuthenticationError)
    async def auth_exception_handler(request: Request, exc: AuthenticationError):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={
                "type": exc.error_type,
                "title": "Unauthorized",
                "status": 401,
                "detail": exc.message,
                "instance": str(request.url.path),
            },
        )

    @app.exception_handler(DomainError)
    async def domain_exception_handler(request: Request, exc: DomainError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "type": exc.error_type,
                "title": "Domain Error",
                "status": exc.status_code,
                "detail": exc.message,
                "instance": str(request.url.path),
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "type": "https://errors.aiops.dev/validation-error",
                "title": "Unprocessable Entity",
                "status": 422,
                "detail": str(exc),
                "invalid_params": jsonable_encoder(exc.errors()),
                "instance": str(request.url.path),
            },
        )

    @app.get("/")
    async def root():
        return {
            "service": "aiops-its-api",
            "version": "0.1.0",
            "status": "healthy",
            "docs": "/docs",
            "openapi": "/openapi.json",
            "health": {
                "live": "/health/live",
                "ready": "/health/ready",
            },
            "endpoints": {
                "alerts": "/api/v1/alerts",
                "bff": "/api/v1/bff",
                "lab": "/api/v1/lab",
                "metrics": "/metrics",
            },
        }

    @app.get("/health/live")
    async def liveness():
        return {"status": "ok", "component": "aiops-its-api"}

    @app.get("/health/ready")
    async def readiness():
        return {"status": "ok", "component": "aiops-its-api"}

    app.include_router(alerts_router)
    app.include_router(chat_router)
    app.include_router(bff_router)
    app.include_router(lab_router)
    app.include_router(demo_router)
    app.include_router(integrations_router)
    app.include_router(telegram_chat_router)
    app.include_router(actions_router)
    app.include_router(targets_router)
    app.include_router(chat_sessions_router)
    app.include_router(incidents_router)
    app.include_router(its_router)
    app.include_router(inventory_router)
    app.include_router(llm_router)

    setup_metrics(app, service_name="aiops-its-api")

    return app


app = create_app()
