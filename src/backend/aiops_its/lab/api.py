"""Public API for configured lab suites and runs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.lab.catalog import LabScenarioNotFoundError
from aiops_its.lab.domain import EnvironmentIdentifier
from aiops_its.lab.runner import LabRunner, LabRunReceipt
from aiops_its.lab.application_catalog import ApplicationNotFoundError
from aiops_its.lab.models import InvalidLabRunTransition, LabRunState
from aiops_its.lab.repository import ActiveLabRunConflictError, LabRunRepository
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
class StartLabRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite_id: NonBlank
    scenario_id: NonBlank
    environment: EnvironmentIdentifier | None = None
    manual_investigation: bool = False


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


@lab_router.get("/applications")
async def list_lab_applications(request: Request):
    applications = request.app.state.application_catalog.list_applications()
    return {"items": [item.to_public_dict() for item in applications], "total": len(applications)}


@lab_router.get("/readiness")
async def get_lab_readiness() -> dict[str, bool | str | None]:
    runtime = AIOpsLabRuntimeClient(settings.AIOPSLAB_RUNTIME_URL, timeout_seconds=3.0)
    try:
        payload = await runtime.readiness()
    except AIOpsLabRuntimeError as exc:
        return {
            "ready": False,
            "runtime": False,
            "kubernetes": False,
            "code": exc.code,
        }
    return {
        "ready": bool(payload.get("ready")),
        "runtime": bool(payload.get("runtime")),
        "kubernetes": bool(payload.get("kubernetes")),
        "code": payload.get("code") if isinstance(payload.get("code"), str) else None,
    }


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
    try:
        return await LabRunner(application_catalog=request.app.state.application_catalog).start(
            session, scenario, body.environment, manual_investigation=body.manual_investigation
        )
    except ApplicationNotFoundError as exc:
        raise HTTPException(status_code=422, detail=str(exc).strip("'")) from exc
    except ActiveLabRunConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@lab_router.get("/runs")
async def list_lab_runs(
    active: bool = Query(True),
    session: AsyncSession = Depends(get_db_session),
):
    if not active:
        raise HTTPException(status_code=422, detail="only active=true is supported")
    runs = await LabRunRepository(session).list_active()
    return {"items": [run.to_public_dict() for run in runs], "total": len(runs)}


@lab_router.get("/runs/{run_id}")
async def get_lab_run(run_id: str, session: AsyncSession = Depends(get_db_session)):
    run = await LabRunRepository(session).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="lab run not found")
    return run.to_public_dict()


@lab_router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_lab_run(run_id: str, session: AsyncSession = Depends(get_db_session)):
    repository = LabRunRepository(session)
    run = await repository.get(run_id, for_update=True)
    if run is None:
        raise HTTPException(status_code=404, detail="lab run not found")
    if run.state not in {
        LabRunState.COMPLETED, LabRunState.FAILED, LabRunState.TIMED_OUT, LabRunState.CANCELLED
    }:
        run.fail("CANCELLED_BY_USER", cancelled=True)
        await repository.save(run)
    return run.to_public_dict()


@lab_router.post("/runs/{run_id}/recover", status_code=status.HTTP_202_ACCEPTED)
async def recover_lab_run(run_id: str, session: AsyncSession = Depends(get_db_session)):
    repository = LabRunRepository(session)
    run = await repository.get(run_id, for_update=True)
    if run is None:
        raise HTTPException(status_code=404, detail="lab run not found")
    try:
        run.request_recovery()
    except InvalidLabRunTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await repository.save(run)
    return run.to_public_dict()
