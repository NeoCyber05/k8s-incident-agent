"""Unit tests for ``list_topology_incidents`` read-model summaries."""

from __future__ import annotations

import pytest
from tests.mongo_seed import seed, flush
from aiops_its.platform_kernel.mongo import commit_unit

from aiops_its.chat_sessions.domain import IncidentStatus
from aiops_its.chat_sessions.persistence import IncidentCaseModel
from aiops_its.its.incident_views import list_topology_incidents


@pytest.fixture
async def session(mongo_session_factory):
    session_factory = mongo_session_factory
    async with session_factory() as db:
        yield db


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
    await seed(session, _incident(alert_id="a1", alert_name="ITSCabinetOverheatPredicted"))
    await flush(session)

    incident = (await list_topology_incidents(session, status=None, limit=10))[0]
    assert incident["predictive"] is True
    assert incident["root_alerts"][0]["predictive"] is True


async def test_outage_root_alert_is_not_predictive(session):
    await seed(session, _incident(alert_id="a1", alert_name="ITSCabinetPowerFailure"))
    await flush(session)

    incident = (await list_topology_incidents(session, status=None, limit=10))[0]
    assert incident["predictive"] is False
    assert incident["root_alerts"][0]["predictive"] is False
