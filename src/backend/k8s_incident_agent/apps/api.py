from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.alerts.api import alerts_router
from k8s_incident_agent.agent.chat.api import chat_router
from k8s_incident_agent.agent.chat.service import ChatRunService
from k8s_incident_agent.apps.demo_api import demo_router
from k8s_incident_agent.bff.api import bff_router
from k8s_incident_agent.bff.k8s_api import k8s_router
from k8s_incident_agent.cloud_topology.api import cloud_topology_router, build_cloud_service
from k8s_incident_agent.bff.sse import MongoLiveEventRelay, sse_broadcaster
from k8s_incident_agent.lab.api import lab_router
from k8s_incident_agent.lab.runner import load_configured_lab_catalog
from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
from k8s_incident_agent.integrations.api import integrations_router
from k8s_incident_agent.platform_kernel import live_events
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import AuthenticationError, DomainError
from k8s_incident_agent.platform_kernel.metrics import setup_metrics
from k8s_incident_agent.platform_kernel.tracing import CloudTracing
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.telegram_chat.api import telegram_chat_router
from k8s_incident_agent.actions.api import actions_router
from k8s_incident_agent.targets.api import targets_router
from k8s_incident_agent.slo.api import slo_router
from k8s_incident_agent.chat_sessions.api import chat_sessions_router
from k8s_incident_agent.chat_sessions.incident_api import incidents_router
from k8s_incident_agent.logformats.api import log_formats_router
from k8s_incident_agent.logformats.preview import shutdown_preview_pool
from k8s_incident_agent.logformats.registry import registry_holder
from k8s_incident_agent.runbooks.api import runbooks_router
from k8s_incident_agent.platform_kernel.mongo import close_mongo_client, get_mongo_database
from k8s_incident_agent.llm.api import chat_model_router, llm_router
from k8s_incident_agent.chat_sessions.context import SessionContextBuilder
from k8s_incident_agent.chat_sessions.service import SessionChatService
from k8s_incident_agent.platform_kernel.mongo import rollback_unit

logger = get_logger("k8s_incident_agent.api")


def create_app(
    session_factory: Any = None,
    *,
    db: AsyncDatabase | None = None,
) -> FastAPI:
    # In-process fallback (tests); real live events broadcast through sse_broadcaster.
    live_events.set_local_dispatch(sse_broadcaster.publish_nowait)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        relay: MongoLiveEventRelay | None = None
        # Live UI events are written to outbox_events; tail them into the SSE broadcaster.
        if session_factory is None:
            relay = MongoLiveEventRelay(sse_broadcaster, db=_app.state.mongo_db)
            try:
                await relay.start()
            except Exception as exc:  # live UI is best-effort; the API must still boot
                logger.warning(f"live_event_relay_unavailable: {exc}")
                relay = None
        if settings.LOG_PROFILE_WATCH_ENABLED:
            target_db = _app.state.mongo_db if hasattr(_app.state, "mongo_db") else get_mongo_database()
            registry_holder().start(target_db)
        try:
            yield
        finally:
            try:
                if relay is not None:
                    await relay.stop()
            finally:
                await registry_holder().stop()
                shutdown_preview_pool()
                _app.state.cloud_tracing.shutdown()
                await close_mongo_client()

    app = FastAPI(
        title="k8s-incident-agent API",
        version="0.1.0",
        description="k8s-incident-agent AIOps Core Management and Ingestion API",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.cloud_tracing = CloudTracing()
    app.state.cloud_tracing.install(app)
    app.state.lab_catalog = load_configured_lab_catalog()
    app.state.application_catalog = load_configured_application_catalog()
    from k8s_incident_agent.targets.resolver import OperationalTargetResolver
    app.state.target_resolver = OperationalTargetResolver(catalog=app.state.application_catalog)

    # Use Mongo by default; accept session_factory if provided for legacy tests
    mongo_db = db if db is not None else get_mongo_database()
    app.state.mongo_db = mongo_db
    app.dependency_overrides[get_mongo_database] = lambda: app.state.mongo_db

    backend_target = session_factory if session_factory is not None else mongo_db
    app.state.cloud_topology_service = build_cloud_service(backend_target)
    app.state.chat_run_service = ChatRunService(
        session_factory=backend_target
    )
    app.state.session_context_builder = SessionContextBuilder(
        backend_target,
        target_resolver=getattr(app.state, "target_resolver", None),
        lab_catalog=getattr(app.state, "lab_catalog", None),
    )
    app.state.session_chat_service = SessionChatService(
        backend_target,
        app.state.session_context_builder,
    )

    if session_factory is not None:
        try:
            from k8s_incident_agent.platform_kernel.database import get_db_session

            async def override_get_db_session():
                async with session_factory() as session:
                    try:
                        yield session
                    except Exception:
                        await rollback_unit(session)
                        raise

            app.dependency_overrides[get_db_session] = override_get_db_session
        except ImportError:
            pass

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
            "service": "k8s-incident-agent-api",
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
        return {"status": "ok", "component": "k8s-incident-agent-api"}

    @app.get("/health/ready")
    async def readiness():
        try:
            mongo = getattr(app.state, "mongo_db", None)
            if mongo is None:
                mongo = get_mongo_database()
            await mongo.command("ping")
            hello = await mongo.command("hello")
            if not hello.get("setName"):
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={"status": "degraded", "reason": "mongo_standalone_not_replica_set"},
                )
            return {"status": "ok", "component": "k8s-incident-agent-api", "replica_set": hello.get("setName")}
        except Exception as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "unavailable", "error": str(exc)},
            )

    app.include_router(alerts_router)
    app.include_router(chat_router)
    app.include_router(bff_router)
    app.include_router(k8s_router)
    app.include_router(cloud_topology_router)
    app.include_router(lab_router)
    app.include_router(demo_router)
    app.include_router(integrations_router)
    app.include_router(telegram_chat_router)
    app.include_router(actions_router)
    app.include_router(targets_router)
    app.include_router(slo_router)
    app.include_router(chat_sessions_router)
    app.include_router(chat_model_router)
    app.include_router(incidents_router)
    app.include_router(llm_router)
    app.include_router(log_formats_router)
    app.include_router(runbooks_router)

    setup_metrics(app, service_name="k8s-incident-agent-api")

    return app


app = create_app()
