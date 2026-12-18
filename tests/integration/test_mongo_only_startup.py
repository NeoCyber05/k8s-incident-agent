"""Integration test ensuring API and all workers start and run with MongoDB only,
without importing SQL dependencies (sqlalchemy, asyncpg, psycopg2, aiosqlite, alembic).
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import httpx
import pytest

MODULES_TO_TEST = [
    "k8s_incident_agent.mongo_bootstrap",
    "k8s_incident_agent.apps.api",
    "k8s_incident_agent.apps.action_worker",
    "k8s_incident_agent.apps.rca_worker",
    "k8s_incident_agent.apps.notification_worker",
    "k8s_incident_agent.apps.telegram_chat_worker",
    "k8s_incident_agent.apps.chat_session_worker",
    "k8s_incident_agent.apps.integration_worker",
    "k8s_incident_agent.apps.outbox_relay",
    "k8s_incident_agent.apps.smart_alert_worker",
    "k8s_incident_agent.lab.worker",
]


@pytest.mark.parametrize("module_name", MODULES_TO_TEST)
def test_modules_import_cleanly_without_sql_dependencies(module_name: str) -> None:
    """Verify that importing entrypoint modules does not touch any SQL libraries."""
    code = f"""
import sys
from importlib.abc import MetaPathFinder

BLOCKED = {{'sqlalchemy', 'asyncpg', 'psycopg2', 'aiosqlite', 'alembic'}}

class BlockSql(MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split('.')[0] in BLOCKED:
            raise ImportError(f'BLOCKED_SQL_IMPORT: {{fullname}}')
        return None

sys.meta_path.insert(0, BlockSql())
import {module_name}
"""
    backend_dir = Path(__file__).resolve().parents[2] / "src" / "backend"
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(backend_dir) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, (
        f"Module {module_name} failed to import cleanly under SQL blocker:\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_api_readiness_and_lifespan(mongo_db) -> None:
    """Verify API creates and responds to health endpoints using Mongo."""
    from k8s_incident_agent.apps.api import create_app

    app = create_app(db=mongo_db)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        live_res = await client.get("/health/live")
        assert live_res.status_code == 200
        assert live_res.json()["status"] == "ok"

        ready_res = await client.get("/health/ready")
        assert ready_res.status_code == 200
        data = ready_res.json()
        assert data["status"] == "ok"
        assert "replica_set" in data


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_workers_single_tick_with_mongo(mongo_db) -> None:
    """Verify each worker can perform one execution iteration directly against MongoDB."""
    from k8s_incident_agent.actions.worker import ActionWorker
    from k8s_incident_agent.apps.integration_worker import IntegrationWorker
    from k8s_incident_agent.apps.outbox_relay import OutboxRelayWorker
    from k8s_incident_agent.chat_sessions.worker import ChatSessionMaintenanceWorker
    from k8s_incident_agent.lab.worker import LabRunWorker

    # Action worker
    action_worker = ActionWorker(db=mongo_db)
    assert await action_worker.run_once() is False

    # Integration worker
    integration_worker = IntegrationWorker(db=mongo_db)
    assert await integration_worker.run_once() is False

    # Outbox relay worker
    outbox_worker = OutboxRelayWorker(db=mongo_db)
    assert await outbox_worker.process_batch(batch_size=10) == 0

    # Chat session maintenance worker
    chat_worker = ChatSessionMaintenanceWorker(db=mongo_db)
    maint_res = await chat_worker.process_once()
    assert maint_res.closed == 0
    assert maint_res.archived == 0
    assert maint_res.titled == 0

    # Lab worker
    lab_worker = LabRunWorker(db=mongo_db)
    assert await lab_worker.process_next() is None
