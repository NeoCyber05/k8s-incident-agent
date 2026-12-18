"""Public API for configured lab suites and runs."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from k8s_incident_agent.lab.catalog import LabScenarioNotFoundError
from k8s_incident_agent.lab.domain import EnvironmentIdentifier
from k8s_incident_agent.lab.drivers import driver_for
from k8s_incident_agent.lab.progress import build_progress_events
from k8s_incident_agent.lab.runner import LabRunner, LabRunReceipt, LabTargetUnavailableError
from k8s_incident_agent.lab.application_catalog import ApplicationNotFoundError
from k8s_incident_agent.lab.models import (
    MAX_DEMO_HOLD_SECONDS,
    MIN_DEMO_HOLD_SECONDS,
    InvalidLabRunTransition,
    LabRun,
    LabRunState,
    RecoveryStatus,
    TERMINAL_STATES,
)
from k8s_incident_agent.lab.repository import ActiveLabRunConflictError, IdempotencyConflictError, LabRunRepository
from k8s_incident_agent.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database


async def get_db(request: Request) -> AsyncDatabase:
    if get_mongo_database in request.app.dependency_overrides:
        override = request.app.dependency_overrides[get_mongo_database]
        result = override()
        if hasattr(result, "__await__"):
            return await result
        return result
    if getattr(request.app.state, "mongo_db", None) is not None:
        return request.app.state.mongo_db
    return get_mongo_database()


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
IdempotencyKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
LabDomain = Literal["cloud"]


class StartLabRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite_id: NonBlank
    scenario_id: NonBlank
    environment: EnvironmentIdentifier | None = None
    manual_investigation: bool = False
    idempotency_key: IdempotencyKey | None = None
    hold_for_demo: bool = False
    demo_hold_seconds: int | None = Field(
        default=None, ge=MIN_DEMO_HOLD_SECONDS, le=MAX_DEMO_HOLD_SECONDS
    )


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
async def get_lab_readiness(
    request: Request,
    domain: LabDomain | None = Query(None),
    suite_id: str | None = Query(None),
    scenario_id: str | None = Query(None),
):
    """Legacy (no query params): AIOpsLab runtime/Kubernetes readiness only.

    Scenario-scoped (``suite_id`` + ``scenario_id``, optionally ``domain``):
    routes through the scenario's own ``LabRuntimeDriver`` and returns every
    check it reports.
    """

    if suite_id is not None or scenario_id is not None:
        if suite_id is None or scenario_id is None:
            raise HTTPException(
                status_code=422, detail="suite_id and scenario_id must be provided together"
            )
        try:
            scenario = request.app.state.lab_catalog.get_scenario(suite_id, scenario_id)
        except LabScenarioNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
        if domain is not None and scenario.domain != domain:
            raise HTTPException(
                status_code=422,
                detail=f"scenario {scenario_id!r} belongs to domain {scenario.domain!r}, not {domain!r}",
            )
        driver = driver_for(scenario.runtime_kind)
        result = await driver.check_readiness(scenario)
        return {
            "ready": result.ready,
            "checks": [check.model_dump(mode="json") for check in result.checks],
        }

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
    db: AsyncDatabase = Depends(get_db),
) -> LabRunReceipt:
    try:
        scenario = request.app.state.lab_catalog.get_scenario(body.suite_id, body.scenario_id)
    except LabScenarioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    try:
        return await LabRunner(application_catalog=request.app.state.application_catalog).start(
            db,
            scenario,
            body.environment,
            manual_investigation=body.manual_investigation,
            idempotency_key=body.idempotency_key,
            hold_for_demo=body.hold_for_demo,
            demo_hold_seconds=body.demo_hold_seconds,
        )
    except ApplicationNotFoundError as exc:
        raise HTTPException(status_code=422, detail=str(exc).strip("'")) from exc
    except LabTargetUnavailableError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ActiveLabRunConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@lab_router.get("/runs")
async def list_lab_runs(
    request: Request,
    active: bool = Query(True),
    domain: LabDomain | None = Query(None),
    db: AsyncDatabase = Depends(get_db),
):
    if not active:
        raise HTTPException(status_code=422, detail="only active=true is supported")
    repository = LabRunRepository(db)
    runs = await repository.list_active(domain)
    items = [run.to_public_dict() for run in runs]
    return {"items": items, "total": len(items)}


@lab_router.get("/runs/{run_id}")
async def get_lab_run(
    run_id: str,
    request: Request,
    db: AsyncDatabase = Depends(get_db),
):
    run = await LabRunRepository(db).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="lab run not found")
    payload = run.to_public_dict()
    payload["cleanup_required"] = False
    # Typed, browser-safe additions alongside the legacy raw fields above:
    # neither derived field can ever surface a simulator token/URL/raw fault
    # payload because both are built only from LabRun's own durable fields.
    payload["progress"] = [event.model_dump(mode="json") for event in build_progress_events(run)]
    payload["observations"] = {
        "baseline": run.baseline_observation,
        "current": run.current_observation,
        "recovery": list(run.recovery_observations),
    }
    return payload


@lab_router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_lab_run(
    run_id: str,
    request: Request,
    db: AsyncDatabase = Depends(get_db),
):
    repository = LabRunRepository(db)
    for _ in range(3):
        run = await repository.get(run_id, for_update=True)
        if run is None:
            raise HTTPException(status_code=404, detail="lab run not found")
        original_revision = run.revision
        if run.state in TERMINAL_STATES:
            return run.to_public_dict()
        elif run.state in {LabRunState.RECOVERING, LabRunState.VERIFYING_RECOVERY}:
            return run.to_public_dict()
        else:
            run.fail("CANCELLED_BY_USER", cancelled=True)
        try:
            if await repository.save_if_revision(run, original_revision):
                return run.to_public_dict()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="Một mô phỏng khác đang chạy. Vui lòng thử lại.") from exc
    raise HTTPException(status_code=409, detail="concurrent update conflict")


@lab_router.post("/runs/{run_id}/recover", status_code=status.HTTP_202_ACCEPTED)
async def recover_lab_run(
    run_id: str,
    request: Request,
    db: AsyncDatabase = Depends(get_db),
):
    repository = LabRunRepository(db)
    for _ in range(3):
        run = await repository.get(run_id, for_update=True)
        if run is None:
            raise HTTPException(status_code=404, detail="lab run not found")
        original_revision = run.revision
        try:
            run.request_recovery()
        except InvalidLabRunTransition as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if await repository.save_if_revision(run, original_revision):
            return run.to_public_dict()
    raise HTTPException(status_code=409, detail="concurrent update conflict")
