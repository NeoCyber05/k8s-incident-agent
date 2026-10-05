"""Unit tests for ``list_topology_incidents`` read-model summaries."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.chat_sessions.domain import IncidentStatus
from aiops_its.chat_sessions.persistence import IncidentCaseModel
from aiops_its.its.incident_views import list_topology_incidents
from aiops_its.platform_kernel.database import Base


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as db:
        yield db
    await engine.dispose()


def _incident(*, alert_id: str, alert_name: str, node_id: str = "CB-01") -> IncidentCaseModel:
    return IncidentCaseModel(
        correlation_key="topology:its-traffic-network:nga-tu-so",
        status=IncidentStatus.OPEN.value,
        title=f"Ngã Tư Sở · {node_id} · {alert_name}",
        context_snapshot={
            "its": {
                "sites": ["nga-tu-so"],
                "root_nodes": [node_id],
                "roles": {
                    alert_id: {
                        "role": "root",
                        "alert_name": alert_name,
                        "node_id": node_id,
                    }
                },
                "blast_radius": None,
                "updated_at": None,
            }
        },
    )


async def test_predictive_root_alert_marks_incident_predictive(session):
    session.add(_incident(alert_id="a1", alert_name="ITSCabinetOverheatPredicted"))
    await session.commit()

    incident = (await list_topology_incidents(session, status=None, limit=10))[0]
    assert incident["predictive"] is True
    assert incident["root_alerts"][0]["predictive"] is True


async def test_outage_root_alert_is_not_predictive(session):
    session.add(_incident(alert_id="a1", alert_name="ITSCabinetPowerFailure"))
    await session.commit()

    incident = (await list_topology_incidents(session, status=None, limit=10))[0]
    assert incident["predictive"] is False
    assert incident["root_alerts"][0]["predictive"] is False
