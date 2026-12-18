"""FastAPI application for the AIOpsLab runtime service."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI

from k8s_incident_agent.lab.application_catalog import ApplicationCatalog
from k8s_incident_agent.aiopslab_runtime.api import router
from k8s_incident_agent.aiopslab_runtime.application_adapter import KubernetesApplicationAdapter
from k8s_incident_agent.aiopslab_runtime.experiment_manager import ExperimentManager
from k8s_incident_agent.aiopslab_runtime.fleet_controller import (
    ApplicationFleetController,
    KubernetesLeaseReader,
)
from k8s_incident_agent.aiopslab_runtime.session_store import SessionReceiptStore
from k8s_incident_agent.aiopslab_runtime.live_scenarios import live_executor_factory
from k8s_incident_agent.platform_kernel.metrics import setup_metrics

logger = logging.getLogger("k8s_incident_agent.aiopslab_runtime")


def resolve_config_paths() -> tuple[Path, Path]:
    repo_root = Path(__file__).resolve().parents[4]
    apps_path = os.environ.get("LAB_APPLICATIONS_PATH")
    sources_path = os.environ.get("TELEMETRY_SOURCES_PATH")

    resolved_apps = Path(apps_path) if apps_path else repo_root / "config" / "lab" / "applications"
    resolved_sources = Path(sources_path) if sources_path else repo_root / "config" / "lab" / "telemetry_sources.yaml"
    return resolved_apps, resolved_sources


def create_app(
    reconcile_on_startup: bool = True,
    start_background_loop: bool = True,
    experiment_manager: ExperimentManager | None = None,
    session_store: SessionReceiptStore | None = None,
) -> FastAPI:
    """Create configured FastAPI instance for AIOpsLab runtime service."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        apps_path, sources_path = resolve_config_paths()
        logger.info(f"Loading application catalog from {apps_path} and {sources_path}")
        catalog = ApplicationCatalog.from_directory(apps_path, sources_path)

        adapter = KubernetesApplicationAdapter()
        lease_reader = KubernetesLeaseReader()
        controller = ApplicationFleetController(
            catalog=catalog,
            adapter=adapter,
            lease_reader=lease_reader,
        )
        app.state.fleet_controller = controller

        # Initialize session store and experiment manager
        store = session_store or SessionReceiptStore(in_memory=True)
        mgr = experiment_manager or ExperimentManager(
            store=store,
            executor_factory=live_executor_factory,
            fleet=controller,
        )
        app.state.session_store = store
        app.state.experiment_manager = mgr

        # Perform initial reconciliation if requested
        if reconcile_on_startup:
            try:
                logger.info("Executing initial target fleet reconciliation...")
                await controller.reconcile_all()
            except Exception as exc:
                logger.error(f"Initial reconciliation failed: {exc}", exc_info=True)

            try:
                logger.info("Executing initial orphan session reconciliation...")
                await mgr.reconcile_orphans()
            except Exception as exc:
                logger.error(f"Initial orphan session reconciliation failed: {exc}", exc_info=True)

        # Launch periodic background loop
        background_task: asyncio.Task[None] | None = None
        if start_background_loop:
            async def _reconcile_loop() -> None:
                interval = int(os.environ.get("RECONCILE_INTERVAL_SECONDS", "30"))
                while True:
                    try:
                        await asyncio.sleep(interval)
                        logger.info("Executing periodic target fleet reconciliation...")
                        await controller.reconcile_all()
                        logger.info("Executing periodic orphan session reconciliation...")
                        await mgr.reconcile_orphans()
                    except asyncio.CancelledError:
                        break
                    except Exception as exc:
                        logger.warning(f"Error in background fleet reconciliation loop: {exc}")

            background_task = asyncio.create_task(_reconcile_loop())

        yield

        if background_task is not None:
            background_task.cancel()
            try:
                await background_task
            except asyncio.CancelledError:
                pass
        logger.info("AIOpsLab runtime service shutdown complete.")

    app = FastAPI(
        title="K8s Incident Agent AIOpsLab Runtime",
        description="Local runtime managing always-on target application fleet and scenario sessions",
        version="1.0.0",
        lifespan=lifespan,
    )
    if session_store is not None:
        app.state.session_store = session_store
    if experiment_manager is not None:
        app.state.experiment_manager = experiment_manager
    app.include_router(router)
    setup_metrics(app, service_name="aiopslab-runtime")
    return app


app = create_app()
