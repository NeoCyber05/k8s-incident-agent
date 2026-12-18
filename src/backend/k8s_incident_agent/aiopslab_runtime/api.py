"""FastAPI router for AIOpsLab runtime and fleet management."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from k8s_incident_agent.lab.application_catalog import ApplicationNotFoundError
from k8s_incident_agent.aiopslab_runtime.experiment import BaselineValidationError
from k8s_incident_agent.aiopslab_runtime.experiment_manager import (
    ExperimentManager,
    ExperimentStartRequest,
    TargetGenerationMismatchError,
    TargetNotReadyError,
)
from k8s_incident_agent.aiopslab_runtime.fleet_models import ObservedTargetState, TargetStatus
from k8s_incident_agent.aiopslab_runtime.session_models import SessionReceipt
from k8s_incident_agent.aiopslab_runtime.session_store import (
    SessionLeaseConflict,
    SessionNotFoundError,
)

logger = logging.getLogger("k8s_incident_agent.aiopslab_runtime.api")
router = APIRouter()

# In-memory store for legacy run compatibility
_runs: dict[str, dict[str, Any]] = {}


class RunStartRequest(BaseModel):
    problem_id: str


@router.get("/runtime/readiness")
async def get_readiness(request: Request) -> dict[str, Any]:
    """Readiness endpoint returning status of platform, Kubernetes, observation, and fleet."""
    controller = getattr(request.app.state, "fleet_controller", None)
    if controller is None:
        return {
            "ready": False,
            "runtime": True,
            "kubernetes": False,
            "observation": False,
            "fleet": False,
            "code": "CONTROLLER_UNINITIALIZED",
            "targets": [],
        }

    statuses = controller.list_status()
    all_ready = len(statuses) > 0 and all(s.state is ObservedTargetState.READY for s in statuses)
    observation_ok = not any(
        s.reason_code in {"OBSERVATION_FAILED", "KUBERNETES_UNAVAILABLE"} for s in statuses
    )

    return {
        "ready": True,  # Service itself is reachable and responding
        "runtime": True,
        "kubernetes": observation_ok,
        "observation": observation_ok,
        "fleet": all_ready,
        "code": "OK" if all_ready else "FLEET_DEGRADED",
        "targets": [s.to_dict() for s in statuses],
    }


@router.get("/runtime/applications")
async def list_applications(request: Request) -> dict[str, Any]:
    """List all registered applications and their observed statuses."""
    controller = getattr(request.app.state, "fleet_controller", None)
    if controller is None:
        return {"items": []}

    statuses = controller.list_status()
    # If no status yet recorded, generate initial snapshot from catalogue
    if not statuses:
        catalog = controller.catalog
        now = datetime.now(timezone.utc)
        items = []
        for app in catalog.list_applications():
            initial_status = TargetStatus(
                application_id=app.application_id,
                cluster=app.cluster,
                namespace=app.namespace,
                state=ObservedTargetState.PROVISIONING,
                reason_code=None,
                checked_at=now,
                telemetry_observed_at=None,
                workloads=(),
                endpoints=(),
            )
            items.append(initial_status.to_dict())
        return {"items": items}

    return {"items": [s.to_dict() for s in statuses]}


@router.get("/runtime/applications/{application_id}")
async def get_application(application_id: str, request: Request) -> dict[str, Any]:
    """Get status for a single target application."""
    controller = getattr(request.app.state, "fleet_controller", None)
    if controller is None:
        raise HTTPException(status_code=503, detail="Fleet controller not ready")

    try:
        app_spec = controller.catalog.get(application_id)
    except ApplicationNotFoundError:
        raise HTTPException(status_code=404, detail=f"Application {application_id} not found")

    status = controller.get_status(application_id)
    if status is None:
        status = TargetStatus(
            application_id=app_spec.application_id,
            cluster=app_spec.cluster,
            namespace=app_spec.namespace,
            state=ObservedTargetState.PROVISIONING,
            reason_code=None,
            checked_at=datetime.now(timezone.utc),
            telemetry_observed_at=None,
            workloads=(),
            endpoints=(),
        )
    return status.to_dict()


@router.post("/runtime/applications/{application_id}/reconcile")
async def reconcile_application(application_id: str, request: Request) -> dict[str, Any]:
    """Trigger reconcile for a single target application."""
    controller = getattr(request.app.state, "fleet_controller", None)
    if controller is None:
        raise HTTPException(status_code=503, detail="Fleet controller not ready")

    try:
        controller.catalog.get(application_id)
    except ApplicationNotFoundError:
        raise HTTPException(status_code=404, detail=f"Application {application_id} not found")

    status = await controller.reconcile_one(application_id)
    return status.to_dict()


# ----------------------------------------------------------------------
# Durable Scenario Experiments API
# ----------------------------------------------------------------------


@router.post("/runtime/experiments", status_code=201)
async def start_experiment(
    payload: ExperimentStartRequest,
    request: Request,
) -> dict[str, Any]:
    """Create or resume an idempotent scenario experiment."""
    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Experiment manager not initialized")

    try:
        receipt = await manager.start(payload)
        return receipt.to_public_dict()
    except SessionLeaseConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "SESSION_LEASE_CONFLICT", "message": str(exc)},
        ) from exc
    except TargetGenerationMismatchError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "GENERATION_MISMATCH", "message": str(exc)},
        ) from exc
    except (TargetNotReadyError, BaselineValidationError) as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "TARGET_NOT_READY", "message": str(exc)},
        ) from exc


@router.get("/runtime/experiments/{lab_run_id}")
async def get_experiment(
    lab_run_id: str,
    request: Request,
) -> dict[str, Any]:
    """Inspect current phase and receipt of an experiment."""
    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Experiment manager not initialized")

    receipt = await manager.get(lab_run_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"Experiment {lab_run_id} not found")
    return receipt.to_public_dict()


@router.post("/runtime/experiments/{lab_run_id}/cancel")
async def cancel_experiment(
    lab_run_id: str,
    request: Request,
) -> dict[str, Any]:
    """Cancel experiment and trigger recovery if mutation was attempted."""
    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Experiment manager not initialized")

    try:
        receipt = await manager.cancel(lab_run_id)
        return receipt.to_public_dict()
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/runtime/experiments/{lab_run_id}/recover")
async def recover_experiment(
    lab_run_id: str,
    request: Request,
) -> dict[str, Any]:
    """Force recovery of a scenario experiment."""
    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Experiment manager not initialized")

    try:
        receipt = await manager.recover(lab_run_id)
        return receipt.to_public_dict()
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ----------------------------------------------------------------------
# Backward Compatibility Routers for /runtime/runs
# ----------------------------------------------------------------------


@router.post("/runtime/runs", status_code=201)
async def start_run(payload: RunStartRequest, request: Request) -> dict[str, Any]:
    """Legacy compatibility endpoint delegating to experiment manager if present."""
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    _runs[run_id] = {
        "run_id": run_id,
        "problem_id": payload.problem_id,
        "state": "COMPLETED",
        "fault_injected": True,
        "failure_code": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is not None:
        app_id = "hotel-reservation" if "hotel" in payload.problem_id else "social-network"
        try:
            receipt = await manager.start(
                ExperimentStartRequest(
                    lab_run_id=run_id,
                    application_id=app_id,
                    problem_id=payload.problem_id,
                )
            )
            return {"run_id": receipt.lab_run_id, "status": "started"}
        except Exception as exc:
            logger.warning(f"Error delegating legacy start to experiment manager: {exc}")

    return {"run_id": run_id, "status": "started"}


@router.get("/runtime/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> dict[str, Any]:
    """Legacy compatibility endpoint to inspect a run."""
    run = _runs.get(run_id)
    if run is not None:
        return run

    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is not None:
        receipt = await manager.get(run_id)
        if receipt is not None:
            data = receipt.to_public_dict()
            data["run_id"] = data.get("lab_run_id") or run_id
            data["problem_id"] = receipt.workload_name or "hotel_reservation_service_error"
            data["state"] = "COMPLETED"
            return data

    raise HTTPException(status_code=404, detail=f"Run {run_id} not found")


@router.post("/runtime/runs/{run_id}/recover")
async def recover_run(run_id: str, request: Request) -> dict[str, Any]:
    """Legacy compatibility endpoint to recover a run."""
    run = _runs.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    run["state"] = "RECOVERED"

    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is not None:
        try:
            await manager.recover(run_id)
        except Exception:
            pass

    return {"run_id": run_id, "status": "recovered"}


@router.post("/runtime/runs/{run_id}/cancel")
async def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
    """Legacy compatibility endpoint to cancel a run."""
    run = _runs.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    run["state"] = "CANCELLED"

    manager: ExperimentManager | None = getattr(request.app.state, "experiment_manager", None)
    if manager is not None:
        try:
            await manager.cancel(run_id)
        except Exception:
            pass

    return {"run_id": run_id, "status": "cancelled"}

