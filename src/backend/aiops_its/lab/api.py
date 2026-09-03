"""Public API for configured lab suites and runs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.lab.catalog import LabScenarioNotFoundError
from aiops_its.lab.domain import EnvironmentIdentifier
from aiops_its.lab.runner import LabRunner, LabRunReceipt
from aiops_its.platform_kernel.database import get_db_session


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
class StartLabRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite_id: NonBlank
    scenario_id: NonBlank
    environment: EnvironmentIdentifier | None = None


lab_router = APIRouter(prefix="/api/v1/lab", tags=["lab"])


@lab_router.get("/suites")
async def list_lab_suites(request: Request):
    suites = request.app.state.lab_catalog.list_suites()
    return {"items": [suite.to_public_dict() for suite in suites], "total": len(suites)}


@lab_router.get("/scenarios")
async def list_lab_scenarios(request: Request, suite_id: str | None = Query(None)):
    try:
        scenarios = request.app.state.lab_catalog.list_scenarios(suite_id)
    except LabScenarioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    return {"items": [scenario.to_public_dict() for scenario in scenarios], "total": len(scenarios)}


@lab_router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_lab_run(
    body: StartLabRunRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> LabRunReceipt:
    try:
        scenario = request.app.state.lab_catalog.get_scenario(body.suite_id, body.scenario_id)
    except LabScenarioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    return await LabRunner().start(session, scenario, body.environment)
