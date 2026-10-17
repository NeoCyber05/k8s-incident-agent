"""Polling orchestrator for real-telemetry AIOpsLab runs.

Two orchestration paths live here side by side:

* The legacy ``_advance`` path -- completely unchanged -- drives any run
  through ``self.runtime`` (an ``AIOpsLabRuntimeClient``-shaped object, or a
  test double with the same duck-typed surface). This is what every
  pre-Task-5 caller and test still gets by default.
* The new ``_advance_demo`` path drives a run through the Task-4
  ``LabRuntimeDriver`` protocol (Cloud or IoT) resolved from an injected
  ``driver_registry``. It adds honest alert correlation (``lab.correlation``),
  sample-verified recovery, and a demo "RCA then hold" phase
  (``AWAITING_DEMO_RECOVERY``) for ``hold_for_demo`` runs.

A worker instance is either a legacy worker (``driver_registry is None``,
the default) or a demo-driver worker (``driver_registry`` given); which path
a given ``process()`` call takes is decided once per worker instance, never
per run, so a single worker is never silently a mix of both wiring styles.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.alerts.documents import alert_from_document
from aiops_its.alerts.domain import AlertRecord, AlertStatus
from aiops_its.alerts.schema import ALERTS_COLLECTION
from aiops_its.lab.correlation import matches_run_alert, recovery_verified
from aiops_its.lab.domain import ObservationSnapshot, ProgressEvent
from aiops_its.lab.drivers import driver_for
from aiops_its.lab.iot_runtime_client import IotRuntimeAmbiguousError, IotRuntimeError
from aiops_its.lab.models import LabRun, LabRunState, RecoveryStatus, TERMINAL_STATES
from aiops_its.lab.predictive import collect_prediction_evidence
from aiops_its.lab.progress import build_progress_events, is_predictive_run
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError
from aiops_its.lab.runtime_contracts import LabRuntimeDriver
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaState
from aiops_its.rca.repository import RcaRepository
from aiops_its.platform_kernel.mongo import open_db

logger = get_logger("aiops_its.lab_worker")

# Reused as the deadline for phases that have no dedicated timeout field on
# LabRun (WAITING_FOR_TARGET, waiting for RCA to start): the alert budget is
# the closest honest proxy for "how long the demo waits for the next signal".
_RCA_START_TIMEOUT_FALLBACK_SECONDS = "alert_timeout_seconds"


class LabRunWorker:
    def __init__(
        self,
        session_factory: Any = None,
        runtime: Any | None = None,
        driver_registry: dict[str, LabRuntimeDriver] | None = None,
        catalog: Any | None = None,
        db: AsyncDatabase | None = None,
    ) -> None:
        if db is None and isinstance(session_factory, AsyncDatabase):
            db = session_factory
        if db is None and session_factory is None:
            from aiops_its.platform_kernel.mongo import get_mongo_database
            db = get_mongo_database()
        self.mongo_db = db
        self.session_factory = session_factory if db is None else None
        self.driver_registry = dict(driver_registry) if driver_registry is not None else None
        self.catalog = catalog
        if self.driver_registry is None:
            self.runtime = runtime or AIOpsLabRuntimeClient(settings.AIOPSLAB_RUNTIME_URL)
        else:
            self.runtime = runtime

    async def process_next(self) -> LabRun | None:
        if self.mongo_db is not None:
            run = await LabRunRepository(self.mongo_db).claim_next()
            if run is None:
                return None
            return await self.process(run.id)
        async with open_db(self.session_factory) as session:
            run = await LabRunRepository(session).claim_next()
        if run is None:
            return None
        return await self.process(run.id)

    async def process(self, run_id: str) -> LabRun | None:
        if self.mongo_db is not None:
            return await self._process_with_session(self.mongo_db, run_id)
        async with open_db(self.session_factory) as session:
            return await self._process_with_session(session, run_id)

    async def _process_with_session(self, session: AsyncSession | AsyncDatabase, run_id: str) -> LabRun | None:
        repository = LabRunRepository(session)
        run = await repository.get(run_id, for_update=True)
        if run is None or run.state in TERMINAL_STATES:
            return run
        try:
            if self.driver_registry is not None:
                await self._advance_demo(session, run)
            else:
                await self._advance(session, run)
        except AIOpsLabRuntimeError as exc:
            logger.warning(f"Lab run {run.id} could not reach runtime: {exc.code}")
            if run.state is LabRunState.RECOVERING:
                run.failure_code = exc.code
                run.pending_terminal_state = LabRunState.FAILED
                run.complete_recovery(succeeded=False)
                await repository.save(run)
                return run
            if (
                run.state in {
                    LabRunState.INJECTING_FAULT,
                    LabRunState.OBSERVING,
                    LabRunState.ALERT_DETECTED,
                    LabRunState.RCA_RUNNING,
                }
                or run.fault_injected
                or run.mutation_attempted
            ):
                run.mutation_attempted = True
                run.fail(exc.code, timed_out=True)
            else:
                run.fail(exc.code)
        except Exception as exc:
            logger.exception(f"Lab run {run.id} failed at {run.state.value}: {exc}")
            if run.state is LabRunState.RECOVERING:
                run.failure_code = f"LAB_{type(exc).__name__.upper()}"
                run.pending_terminal_state = LabRunState.FAILED
                run.complete_recovery(succeeded=False)
                await repository.save(run)
                return run
            if (
                run.state in {
                    LabRunState.INJECTING_FAULT,
                    LabRunState.OBSERVING,
                    LabRunState.ALERT_DETECTED,
                    LabRunState.RCA_RUNNING,
                }
                or run.fault_injected
                or run.mutation_attempted
            ):
                run.mutation_attempted = True
                run.fail(f"LAB_{type(exc).__name__.upper()}", timed_out=True)
            else:
                run.fail(f"LAB_{type(exc).__name__.upper()}")
        if self.driver_registry is not None:
            run.claimed_at = None
            await repository.save_if_revision(run, run.revision)
        else:
            await repository.save(run)
        return run

    async def fail_run(
        self, run_id: str, code: str, *, timed_out: bool = False, cancelled: bool = False
    ) -> LabRun | None:
        if self.mongo_db is not None:
            repository = LabRunRepository(self.mongo_db)
            run = await repository.get(run_id, for_update=True)
            if run is None:
                return None
            run.fail(code, timed_out=timed_out, cancelled=cancelled)
            await repository.save(run)
            return run
        async with open_db(self.session_factory) as session:
            repository = LabRunRepository(session)
            run = await repository.get(run_id, for_update=True)
            if run is None:
                return None
            run.fail(code, timed_out=timed_out, cancelled=cancelled)
            await repository.save(run)
            return run

    async def _is_target_ready(self, run: LabRun) -> bool:
        if hasattr(self.runtime, "target_state"):
            return getattr(self.runtime, "target_state") == "READY"
        if hasattr(self.runtime, "get_target_status"):
            try:
                status = await self.runtime.get_target_status(run.application_id)
                return status.get("state") == "READY"
            except Exception:
                return True
        return True

    async def _advance(self, session: AsyncSession, run: LabRun) -> None:
        if run.state is LabRunState.QUEUED:
            if not await self._is_target_ready(run):
                run.transition_to(LabRunState.WAITING_FOR_TARGET)
                return
            run.transition_to(LabRunState.ACQUIRING_LEASE)
            await self._start_session(run)
            return

        if run.state is LabRunState.WAITING_FOR_TARGET:
            if not await self._is_target_ready(run):
                return
            run.transition_to(LabRunState.ACQUIRING_LEASE)
            await self._start_session(run)
            return

        if run.state is LabRunState.ACQUIRING_LEASE:
            await self._start_session(run)
            return

        if run.state in {
            LabRunState.PREPARING_APPLICATION,
            LabRunState.VERIFYING_BASELINE,
            LabRunState.STARTING_EXPERIMENT_WORKLOAD,
            LabRunState.STARTING_WORKLOAD,
            LabRunState.INJECTING_FAULT,
        }:
            status = getattr(self.runtime, "receipt", None)
            if status is None:
                if hasattr(self.runtime, "get_experiment"):
                    status = await self.runtime.get_experiment(run.id)
                else:
                    status = await self.runtime.get(self._runtime_id(run))

            if status.get("mutation_attempted"):
                run.mutation_attempted = True

            runtime_state = status.get("phase") or status.get("state")
            if runtime_state in {"FAILED", "RECOVERY_FAILED"}:
                run.fault_injected = bool(status.get("fault_injected") or status.get("mutation_attempted"))
                run.fail(str(status.get("failure_code") or "RUNTIME_FAILED"))
                return
            if runtime_state == "PREPARING":
                if run.state is LabRunState.PREPARING_APPLICATION:
                    run.transition_to(LabRunState.VERIFYING_BASELINE)
                return
            if runtime_state in {"BASELINE_READY", "WORKLOAD_RUNNING", "FAULT_ACTIVE"}:
                self._advance_to_observation(run, runtime_state)
                return
            if runtime_state == "INJECTING_FAULT" and status.get("mutation_attempted"):
                run.mutation_attempted = True
                run.fail("RUNTIME_TIMEOUT", timed_out=True)
                return
            return

        if run.state is LabRunState.OBSERVING:
            # Heartbeat lease renewal
            if hasattr(self.runtime, "renew_lease"):
                try:
                    await self.runtime.renew_lease(run.id)
                except Exception:
                    pass

            alert = await self._find_matching_alert(session, run)
            if alert is not None:
                run.alert_id = alert.id
                run.transition_to(LabRunState.ALERT_DETECTED)
            elif self._phase_expired(run, run.alert_timeout_seconds):
                run.fail("ALERT_TIMEOUT", timed_out=True)
            return

        if run.state is LabRunState.ALERT_DETECTED:
            if run.manual_investigation:
                run.transition_to(LabRunState.AWAITING_MANUAL_RECOVERY)
                return
            rca = await RcaRepository(session).get_latest_run_for_alert(run.alert_id or "")
            if rca is not None:
                run.rca_run_id = rca.id
                run.transition_to(LabRunState.RCA_RUNNING)
            return

        if run.state is LabRunState.RCA_RUNNING:
            if hasattr(self.runtime, "renew_lease"):
                try:
                    await self.runtime.renew_lease(run.id)
                except Exception:
                    pass

            rca = await RcaRepository(session).get_run_by_id(run.rca_run_id or "")
            if rca is None or rca.state not in {RcaState.COMPLETED, RcaState.FAILED, RcaState.INSUFFICIENT_DATA}:
                return
            if rca.state in {RcaState.FAILED, RcaState.INSUFFICIENT_DATA}:
                run.fail("RCA_INSUFFICIENT_DATA" if rca.state is RcaState.INSUFFICIENT_DATA else "RCA_FAILED")
                return
            run.transition_to(LabRunState.RECOVERING)
            await self._recover(run)
            return

        if run.state is LabRunState.AWAITING_MANUAL_RECOVERY:
            if run.recovery_requested or self._phase_expired(run, run.manual_hold_seconds):
                run.transition_to(LabRunState.RECOVERING)
                await self._recover(run)
            return

        if run.state is LabRunState.RECOVERING:
            await self._recover(run)
            return

        if run.state is LabRunState.VERIFYING_RECOVERY:
            if isinstance(session, AsyncDatabase):
                doc = await session[ALERTS_COLLECTION].find_one({"_id": run.alert_id}) if run.alert_id else None
                alert = alert_from_document(doc) if doc else None
                if alert is None or alert.status == AlertStatus.RESOLVED:
                    run.transition_to(LabRunState.COMPLETED)
                elif self._phase_expired(run, run.recovery_timeout_seconds):
                    run.fail("RECOVERY_ALERT_TIMEOUT", timed_out=True)
            else:
                from aiops_its.alerts.persistence import AlertRecordModel
                alert = await session.get(AlertRecordModel, run.alert_id) if run.alert_id else None
                if alert is None or alert.status == AlertStatus.RESOLVED.value:
                    run.transition_to(LabRunState.COMPLETED)
                elif self._phase_expired(run, run.recovery_timeout_seconds):
                    run.fail("RECOVERY_ALERT_TIMEOUT", timed_out=True)

    async def _start_session(self, run: LabRun) -> None:
        receipt = getattr(self.runtime, "receipt", None)
        if receipt is None:
            if hasattr(self.runtime, "start_experiment"):
                receipt = await self.runtime.start_experiment({
                    "lab_run_id": run.id,
                    "application_id": run.application_id,
                    "problem_id": run.problem_id,
                    "namespace": run.namespace,
                    "target_generation": run.target_generation,
                    "ttl_seconds": max(
                        900,
                        run.baseline_timeout_seconds + run.alert_timeout_seconds + run.recovery_timeout_seconds
                        + (run.manual_hold_seconds if run.manual_investigation else 0),
                    ),
                })
            else:
                receipt = await self.runtime.start(run.problem_id)

        run.runtime_run_id = str(receipt.get("run_id") or receipt.get("lab_run_id") or run.id)
        run.runtime_session_id = receipt.get("receipt_name") or receipt.get("runtime_session_id")
        run.lease_name = receipt.get("lease_name")
        run.mutation_receipt_name = receipt.get("receipt_name") or receipt.get("mutation_receipt_name")
        run.target_generation = receipt.get("target_generation") or run.target_generation
        if receipt.get("mutation_attempted"):
            run.mutation_attempted = True
        if receipt.get("mutation_confirmed"):
            run.fault_injected = True

        run.transition_to(LabRunState.VERIFYING_BASELINE)
        phase = receipt.get("phase") or receipt.get("state")
        if phase in {"BASELINE_READY", "WORKLOAD_RUNNING", "FAULT_ACTIVE"}:
            self._advance_to_observation(run, phase)

    def _advance_to_observation(self, run: LabRun, runtime_state: str) -> None:
        targets = {
            "BASELINE_READY": LabRunState.STARTING_EXPERIMENT_WORKLOAD,
            "WORKLOAD_RUNNING": LabRunState.INJECTING_FAULT,
            "FAULT_ACTIVE": LabRunState.OBSERVING,
        }
        target = targets.get(runtime_state, LabRunState.OBSERVING)
        while run.state != target:
            if run.state is LabRunState.PREPARING_APPLICATION:
                run.transition_to(LabRunState.VERIFYING_BASELINE)
            elif run.state is LabRunState.VERIFYING_BASELINE:
                run.transition_to(LabRunState.STARTING_EXPERIMENT_WORKLOAD)
            elif run.state in {LabRunState.STARTING_WORKLOAD, LabRunState.STARTING_EXPERIMENT_WORKLOAD}:
                run.transition_to(LabRunState.INJECTING_FAULT)
            elif run.state is LabRunState.INJECTING_FAULT:
                run.mutation_attempted = True
                run.fault_injected = True
                run.transition_to(LabRunState.OBSERVING)
            else:
                break

    async def _recover(self, run: LabRun) -> None:
        if hasattr(self.runtime, "recover_experiment"):
            result = await self.runtime.recover_experiment(run.id)
        elif run.runtime_run_id:
            result = await self.runtime.recover(run.runtime_run_id)
        else:
            result = {}

        phase = result.get("phase") or result.get("state")
        if phase != "RECOVERED":
            run.complete_recovery(succeeded=False)
            run.failure_code = "RECOVERY_FAILED"
            return

        if run.pending_terminal_state is not None:
            run.complete_recovery(succeeded=True)
        else:
            run.recovery_status = RecoveryStatus.SUCCEEDED
            run.transition_to(LabRunState.VERIFYING_RECOVERY)

    # ------------------------------------------------------------------
    # Demo-driver orchestration (Task 5): drives LabRuntimeDriver-based runs.
    # ------------------------------------------------------------------

    @staticmethod
    def _snapshot_from_dict(data: dict[str, Any]) -> ObservationSnapshot:
        """Rebuild a strict ``ObservationSnapshot`` from its ``model_dump(mode='json')`` form.

        ``ObservationSnapshot`` is a strict model (no implicit str->datetime
        coercion), so the ISO-8601 strings produced by ``record_observation``
        must be parsed back into real ``datetime`` objects before validating.
        """

        from aiops_its.lab.domain import ObservedSample

        def parse(value: Any) -> datetime | None:
            if not value:
                return None
            parsed = datetime.fromisoformat(str(value))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

        samples = tuple(
            ObservedSample(
                key=sample["key"],
                value=sample.get("value"),
                observed_at=parse(sample.get("observed_at")),
                source=sample["source"],
                normal=sample.get("normal"),
            )
            for sample in data.get("samples", ())
        )
        return ObservationSnapshot(
            captured_at=parse(data["captured_at"]),
            samples=samples,
            complete=data["complete"],
            normal=data["normal"],
        )

    def _driver_for(self, run: LabRun) -> LabRuntimeDriver:
        if self.runtime is not None:
            return self.runtime
        registry = self.driver_registry or {}
        driver = registry.get(run.runtime_kind)
        if driver is not None:
            return driver
        return driver_for(run.runtime_kind)

    async def _sync_observation_fields(self, repository: LabRunRepository, run: LabRun) -> None:
        """Pull ``record_observation``'s just-committed writes back onto ``run``.

        ``record_observation`` mutates its own ``model.to_domain()`` copy and
        commits independently of the ``run`` dataclass ``process()`` holds;
        without this, the later blind ``repository.save(run)`` at the end of
        the tick would overwrite that commit with ``run``'s stale, pre-commit
        observation fields.
        """

        refreshed = await repository.get(run.id)
        if refreshed is None:
            return
        run.baseline_observation = refreshed.baseline_observation
        run.current_observation = refreshed.current_observation
        run.recovery_observations = list(refreshed.recovery_observations)
        run.progress_events = list(refreshed.progress_events)

    async def _find_correlated_alerts(self, session: Any, run: LabRun) -> list[AlertRecord]:
        if isinstance(session, AsyncDatabase) or hasattr(session, "__getitem__"):
            cursor = session[ALERTS_COLLECTION].find({
                "status": AlertStatus.FIRING.value,
                "last_seen_at": {"$gte": run.created_at},
            }).sort("last_seen_at", 1)
            records = [alert_from_document(d) async for d in cursor]
            return [rec for rec in records if matches_run_alert(run, rec)]
        return []

    async def _reconcile_after_io(self, repository: LabRunRepository, run: LabRun) -> bool:
        """Re-read the row after a network call and merge in intent that landed meanwhile.

        A concurrent API call (cancel/request_recovery) committed through its
        own session while this worker's driver I/O was in flight. Returns
        False when the run has since become terminal -- the caller must drop
        its own result rather than resurrect a run someone else closed out.
        """

        current = await repository.get(run.id)
        if current is None:
            return False
        if current.state in TERMINAL_STATES:
            run.__dict__.update(current.__dict__)
            return False
        if current.recovery_requested and not run.recovery_requested:
            run.recovery_requested = True
        if current.pending_terminal_state is not None and run.pending_terminal_state is None:
            run.pending_terminal_state = current.pending_terminal_state
            run.failure_code = current.failure_code
            run.state = current.state
        run.revision = current.revision
        return True

    async def _advance_demo(self, session: AsyncSession, run: LabRun) -> None:
        driver = self._driver_for(run)
        repository = LabRunRepository(session)

        if run.state in {LabRunState.QUEUED, LabRunState.WAITING_FOR_TARGET}:
            ready = await self._demo_target_ready(driver, run)
            if not ready:
                if run.state is LabRunState.QUEUED:
                    run.transition_to(LabRunState.WAITING_FOR_TARGET)
                elif self._phase_expired(run, run.baseline_timeout_seconds):
                    run.fail("TARGET_NOT_READY", timed_out=True)
                return
            run.transition_to(LabRunState.ACQUIRING_LEASE)
            run.transition_to(LabRunState.VERIFYING_BASELINE)
            return

        if run.state is LabRunState.ACQUIRING_LEASE:
            run.transition_to(LabRunState.VERIFYING_BASELINE)
            return

        if run.state is LabRunState.VERIFYING_BASELINE:
            snapshot = await driver.verify_baseline(run)
            if not await self._reconcile_after_io(repository, run):
                return
            await repository.record_observation(run.id, snapshot, list(build_progress_events(run)))
            await self._sync_observation_fields(repository, run)
            if snapshot.complete:
                run.baseline_observation = snapshot.model_dump(mode="json")
                run.transition_to(LabRunState.STARTING_EXPERIMENT_WORKLOAD)
                await self._demo_start_mutation(repository, run, driver)
            elif self._phase_expired(run, run.baseline_timeout_seconds):
                run.fail("BASELINE_TIMEOUT", timed_out=True)
            return

        if run.state in {LabRunState.STARTING_EXPERIMENT_WORKLOAD, LabRunState.INJECTING_FAULT}:
            await self._demo_start_mutation(repository, run, driver)
            return

        if run.state is LabRunState.OBSERVING:
            await self._demo_renew(driver, run)
            snapshot = await driver.verify_baseline(run)
            run.current_observation = snapshot.model_dump(mode="json")
            if is_predictive_run(run):
                evidence = await collect_prediction_evidence(run, session)
                if evidence is not None:
                    run.prediction_evidence = evidence.model_dump(mode="json")
                    if run.actual_limit_crossed_at is None and evidence.observed is not None:
                        is_crossed = False
                        if evidence.limit is not None:
                            if evidence.algorithm == "robust_linear" and evidence.observed >= evidence.limit:
                                is_crossed = True
                            elif evidence.algorithm == "predict_linear" and evidence.observed <= evidence.limit:
                                is_crossed = True
                        if is_crossed:
                            run.actual_limit_crossed_at = datetime.now(timezone.utc)
            await repository.record_observation(run.id, snapshot, list(build_progress_events(run)))
            await self._sync_observation_fields(repository, run)

            alerts = await self._find_correlated_alerts(session, run)
            if alerts:
                alert = alerts[0]
                run.alert_id = alert.id
                if alert.id not in run.linked_alert_ids:
                    run.linked_alert_ids = [*run.linked_alert_ids, alert.id]
                run.transition_to(LabRunState.ALERT_DETECTED)
            elif self._phase_expired(run, run.alert_timeout_seconds):
                run.fail("ALERT_TIMEOUT", timed_out=True)
            return

        if run.state is LabRunState.ALERT_DETECTED:
            if run.manual_investigation:
                run.transition_to(LabRunState.AWAITING_MANUAL_RECOVERY)
                return
            rca = await RcaRepository(session).get_latest_run_for_alert(run.alert_id or "")
            if rca is not None:
                run.rca_run_id = rca.id
                run.transition_to(LabRunState.RCA_RUNNING)
            elif self._phase_expired(run, run.alert_timeout_seconds):
                run.fail("RCA_NOT_STARTED", timed_out=True)
            return

        if run.state is LabRunState.RCA_RUNNING:
            await self._demo_renew(driver, run)
            rca = await RcaRepository(session).get_run_by_id(run.rca_run_id or "")
            if rca is None:
                if self._phase_expired(run, run.alert_timeout_seconds):
                    run.fail("RCA_TIMEOUT", timed_out=True)
                return
            if rca.state not in {RcaState.COMPLETED, RcaState.FAILED, RcaState.INSUFFICIENT_DATA}:
                return
            if rca.state in {RcaState.FAILED, RcaState.INSUFFICIENT_DATA}:
                # Record the RCA failure and still proceed to recovery even
                # though analysis never produced a usable report.
                run.fail("RCA_INSUFFICIENT_DATA" if rca.state is RcaState.INSUFFICIENT_DATA else "RCA_FAILED")
                await self._demo_recover(repository, run, driver)
                return
            if run.recovery_requested:
                run.transition_to(LabRunState.RECOVERING)
                await self._demo_recover(repository, run, driver)
            elif run.hold_for_demo:
                run.transition_to(LabRunState.AWAITING_DEMO_RECOVERY)
            else:
                run.transition_to(LabRunState.RECOVERING)
                await self._demo_recover(repository, run, driver)
            return

        if run.state is LabRunState.AWAITING_DEMO_RECOVERY:
            if run.recovery_requested or self._phase_expired(run, run.demo_hold_seconds):
                run.transition_to(LabRunState.RECOVERING)
                await self._demo_recover(repository, run, driver)
            return

        if run.state is LabRunState.AWAITING_MANUAL_RECOVERY:
            if run.recovery_requested or self._phase_expired(run, run.manual_hold_seconds):
                run.transition_to(LabRunState.RECOVERING)
                await self._demo_recover(repository, run, driver)
            return

        if run.state is LabRunState.RECOVERING:
            await self._demo_recover(repository, run, driver)
            return

        if run.state is LabRunState.VERIFYING_RECOVERY:
            snapshot = await driver.verify_baseline(run)
            for alert in await self._find_correlated_alerts(session, run):
                if alert.id not in run.linked_alert_ids:
                    run.linked_alert_ids.append(alert.id)
            await repository.record_observation(run.id, snapshot, list(build_progress_events(run)))
            await self._sync_observation_fields(repository, run)

            linked_alerts = ()
            if run.linked_alert_ids:
                if isinstance(session, AsyncDatabase) or hasattr(session, "__getitem__"):
                    cursor = session[ALERTS_COLLECTION].find({"_id": {"$in": run.linked_alert_ids}})
                    linked_alerts = tuple([alert_from_document(doc) async for doc in cursor])

            fresh_samples = tuple(
                self._snapshot_from_dict(observation) for observation in run.recovery_observations
            )
            if recovery_verified(run, samples=fresh_samples, linked_alerts=linked_alerts):
                try:
                    await driver.release(run)
                except Exception:
                    logger.exception(f"Lab run {run.id} recovered but releasing the driver session failed")
                    if self._phase_expired(run, run.recovery_timeout_seconds):
                        run.failure_code = run.failure_code or "SESSION_RELEASE_FAILED"
                        run.pending_terminal_state = run.pending_terminal_state or LabRunState.FAILED
                        run.complete_recovery(succeeded=False)
                    return
                if run.pending_terminal_state is not None:
                    run.complete_recovery(succeeded=True)
                else:
                    run.transition_to(LabRunState.COMPLETED)
            elif self._phase_expired(run, run.recovery_timeout_seconds):
                run.failure_code = run.failure_code or "RECOVERY_VERIFICATION_TIMEOUT"
                run.pending_terminal_state = run.pending_terminal_state or LabRunState.TIMED_OUT
                run.complete_recovery(succeeded=False)
            return

    async def _demo_target_ready(self, driver: LabRuntimeDriver, run: LabRun) -> bool:
        if self.catalog is None:
            return True
        try:
            scenario = self.catalog.get_scenario(run.suite_id, run.scenario_id)
        except Exception:
            # An unresolvable scenario can never become ready; treat it the
            # same as an explicit not-ready readiness check result.
            return False
        readiness = await driver.check_readiness(scenario)
        return readiness.ready

    async def _demo_renew(self, driver: LabRuntimeDriver, run: LabRun) -> None:
        try:
            await driver.renew(run)
        except Exception as exc:
            # Renewal failure never mutates the run further this tick --
            # the next poll retries, bounded by the phase's own deadline.
            logger.warning(f"Lab run {run.id} lease renewal failed: {exc}")

    async def _demo_start_mutation(
        self, repository: LabRunRepository, run: LabRun, driver: LabRuntimeDriver
    ) -> None:
        if run.recovery_requested:
            # A previous worker may have crashed after starting but before saving its receipt.
            try:
                receipt = await driver.status(run)
            except IotRuntimeError as exc:
                if exc.code != "IOT_RUNTIME_NOT_FOUND":
                    raise
                run.fail("CANCELLED_BY_USER", cancelled=True)
                return
        else:
            # Persist the start phase so a concurrent stop waits for its receipt instead of terminalizing.
            if not await repository.save_if_revision(run, run.revision):
                return
            try:
                receipt = await driver.start(run)
            except IotRuntimeAmbiguousError:
                # A timed-out start may have landed; reconcile before deciding its outcome.
                receipt = await driver.status(run)

        for _ in range(3):
            if not await self._reconcile_after_io(repository, run):
                return
            run.runtime_run_id = receipt.run_id
            run.runtime_session_id = receipt.generation
            run.mutation_attempted = run.mutation_attempted or receipt.mutation_attempted
            if receipt.mutation_confirmed:
                run.fault_injected = True
                run.fault_started_at = receipt.fault_started_at or run.fault_started_at or datetime.now(timezone.utc)
            if run.recovery_requested:
                run.fail("CANCELLED_BY_USER", cancelled=True)
            elif receipt.failure_code and not receipt.mutation_confirmed:
                run.fail(receipt.failure_code, timed_out=run.mutation_attempted)
            elif receipt.mutation_confirmed:
                if run.state is LabRunState.STARTING_EXPERIMENT_WORKLOAD:
                    run.transition_to(LabRunState.INJECTING_FAULT)
                if run.state is LabRunState.INJECTING_FAULT:
                    run.transition_to(LabRunState.OBSERVING)
            elif self._phase_expired(run, run.baseline_timeout_seconds):
                run.fail("MUTATION_TIMEOUT", timed_out=True)
            # Never discard a received session generation because a stop raced its write.
            if await repository.save_if_revision(run, run.revision):
                return

    async def _demo_recover(self, repository: LabRunRepository, run: LabRun, driver: LabRuntimeDriver) -> None:
        if run.recovery_started_at is None:
            run.recovery_started_at = datetime.now(timezone.utc)

        try:
            receipt = await driver.recover(run)
        except IotRuntimeAmbiguousError:
            receipt = await driver.status(run)

        proceed = await self._reconcile_after_io(repository, run)
        if not proceed:
            return

        if receipt.recovery_confirmed:
            run.recovery_status = RecoveryStatus.SUCCEEDED
            run.transition_to(LabRunState.VERIFYING_RECOVERY)
            return

        if run.pending_terminal_state is not None:
            run.complete_recovery(succeeded=False)
        else:
            run.failure_code = receipt.failure_code or "RECOVERY_FAILED"
            run.complete_recovery(succeeded=False)

    async def _find_matching_alert(self, session: Any, run: LabRun):
        if isinstance(session, AsyncDatabase) or hasattr(session, "__getitem__"):
            cursor = session[ALERTS_COLLECTION].find({
                "environment": run.environment,
                "status": AlertStatus.FIRING.value,
                "last_seen_at": {"$gte": run.created_at},
            }).sort("last_seen_at", 1)
            async for doc in cursor:
                labels = doc.get("labels") or {}
                if labels.get("application") != run.application_id:
                    continue
                if labels.get("namespace") != run.namespace:
                    continue
                source = labels.get("telemetry_source", run.telemetry_source)
                if source == run.telemetry_source:
                    return alert_from_document(doc)
        return None

    @staticmethod
    def _runtime_id(run: LabRun) -> str:
        if not run.runtime_run_id:
            raise AIOpsLabRuntimeError("runtime run ID is missing")
        return run.runtime_run_id

    @staticmethod
    def _phase_expired(run: LabRun, timeout_seconds: int) -> bool:
        last = datetime.fromisoformat(run.transitions[-1]["at"])
        return (datetime.now(timezone.utc) - last).total_seconds() >= timeout_seconds

    async def run_loop(self, poll_interval_seconds: float = 1.0) -> None:
        logger.info("Starting AIOpsLab run worker polling loop")
        while True:
            try:
                if await self.process_next() is None:
                    await asyncio.sleep(poll_interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(f"AIOpsLab worker polling pass failed: {exc}")
                await asyncio.sleep(poll_interval_seconds)


async def main(db: AsyncDatabase | None = None) -> None:
    # Wired through lab.runner.build_configured_lab_worker() so the deployed
    # worker drives both Cloud and IoT runs through the Task-5 LabRuntimeDriver
    # path (driver_registry) instead of the legacy runtime=-only default.
    from aiops_its.lab.runner import build_configured_lab_worker

    await build_configured_lab_worker(db=db).run_loop()


if __name__ == "__main__":
    asyncio.run(main())
