"""Simulator session-ownership control plane.

Gives one IoT lab run exclusive ownership of the simulator's fault-injection
state machine while that fault is active. ``SimulatorControl`` sits in front
of the existing legacy ``ScenarioRunner``/``FieldSimulator`` engine: it is the
only thing allowed to call ``runner.start``/``simulator.recover`` while a run
owns the engine, and it persists every mutation intent/confirmation to a
durable SQLite ledger (``ControlStore``) so ownership survives a process
restart without ever replaying a fault.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from aiops_its.its.simulator.control_store import ControlStore, row_to_receipt
from aiops_its.its.simulator.engine import SimulatorError
from aiops_its.its.topology import Topology
from aiops_its.lab.domain import RuntimeReceipt

if TYPE_CHECKING:
    from aiops_its.its.simulator.app import SimulatorRuntime

_TARGET_KINDS = {"device", "cabinet", "uplink", "switch"}


class SimulatorControlError(RuntimeError):
    """Raised with a machine-readable ``code`` for the HTTP layer to map."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


def _now() -> datetime:
    return datetime.now(timezone.utc)


class SimulatorControl:
    """Owns the decision of who may mutate the simulator engine right now."""

    def __init__(
        self,
        store: ControlStore,
        runtime: "SimulatorRuntime",
        *,
        topology: Topology | None = None,
    ) -> None:
        self.store = store
        self.runtime = runtime
        # Unrestricted topology (includes real-hardware sites) so target
        # overrides can be rejected with a specific reason instead of a
        # generic "unknown target".
        self.topology = topology if topology is not None else runtime.simulator.topology

    @property
    def owner_run_id(self) -> str | None:
        run_id, _generation = self.store.get_owner()
        return run_id

    @property
    def owner_generation(self) -> str | None:
        _run_id, generation = self.store.get_owner()
        return generation

    def is_owned(self) -> bool:
        return self.owner_run_id is not None

    # -- validation -----------------------------------------------------

    def _validate_scenario(self, scenario_name: str) -> None:
        if scenario_name not in self.runtime.runner.catalog:
            raise SimulatorControlError(
                "SIMULATOR_UNKNOWN_SCENARIO", f"unknown scenario {scenario_name!r}"
            )

    def _validate_target(self, target_id: str | None) -> None:
        if target_id is None:
            return
        node = self.topology.get(target_id)
        if node is None or node.kind not in _TARGET_KINDS:
            raise SimulatorControlError("SIMULATOR_UNKNOWN_TARGET", f"unknown target {target_id!r}")
        source = self.topology.telemetry_source(target_id)
        if source != "simulator":
            raise SimulatorControlError(
                "SIMULATOR_TARGET_UNAVAILABLE",
                f"target {target_id!r} is backed by real hardware telemetry, not the simulator",
            )
        if target_id not in self.runtime.simulator.topology:
            raise SimulatorControlError("SIMULATOR_UNKNOWN_TARGET", f"unknown target {target_id!r}")

    def _engine_has_unmanaged_fault(self) -> bool:
        """True when the legacy (un-owned) control surface already injected a fault."""
        if self.runtime.runner.active:
            return True
        summary = self.runtime.simulator.fault_summary()
        if summary["devices"] or summary["collector_stalled"]:
            return True
        if any(not ok for ok in summary["uplinks_ok"].values()):
            return True
        if any(not ok for ok in summary["switches_ok"].values()):
            return True
        if any(not c["grid_ok"] or not c["fan_ok"] for c in summary["cabinets"].values()):
            return True
        return False

    # -- mutating session lifecycle --------------------------------------

    async def owner(self) -> RuntimeReceipt | None:
        """Read ownership without advancing TTL or changing simulator state."""
        async with self.runtime.lock:
            run_id, _generation = self.store.get_owner()
            row = self.store.get_session(run_id) if run_id else None
            return row_to_receipt(row) if row is not None else None

    async def start(
        self, run_id: str, scenario_name: str, target_id: str | None, ttl_seconds: int
    ) -> RuntimeReceipt:
        async with self.runtime.lock:
            owner_run_id, _owner_generation = self.store.get_owner()
            if owner_run_id is not None and owner_run_id != run_id:
                raise SimulatorControlError(
                    "SIMULATOR_BUSY", f"simulator is owned by run {owner_run_id!r}"
                )
            if owner_run_id == run_id:
                # Same run starts once: idempotent re-start returns the existing receipt.
                existing = self.store.get_session(run_id)
                if existing is not None and existing["phase"] in ("starting", "active"):
                    return row_to_receipt(existing)

            if owner_run_id is None and self._engine_has_unmanaged_fault():
                raise SimulatorControlError(
                    "SIMULATOR_BUSY",
                    "an unmanaged active fault is already present; recover it before starting a session",
                )

            self._validate_scenario(scenario_name)
            self._validate_target(target_id)

            expires_at = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
            # Commit mutation intent before touching truth.
            self.store.begin_session(run_id, scenario_name, target_id, ttl_seconds, expires_at=expires_at)
            try:
                self.runtime.runner.start(scenario_name)
            except SimulatorError as exc:
                self.store.fail_session(run_id, "SIMULATOR_START_FAILED")
                raise SimulatorControlError("SIMULATOR_START_FAILED", str(exc)) from exc
            # Confirm the mutation only after the engine call actually succeeded.
            row = self.store.confirm_mutation(
                run_id,
                fault_started_at=_now().isoformat(),
                sim_seconds=self.runtime.simulator.sim_seconds,
            )
            return row_to_receipt(row)

    async def status(self, run_id: str) -> RuntimeReceipt:
        async with self.runtime.lock:
            await self._enforce_ttl_locked(run_id)
            row = self.store.get_session(run_id)
            if row is None:
                raise SimulatorControlError("SIMULATOR_SESSION_NOT_FOUND", f"no session for run {run_id!r}")
            return row_to_receipt(row)

    async def _enforce_ttl_locked(self, run_id: str) -> None:
        """Expiry initiates owner-only recovery before release."""
        row = self.store.get_session(run_id)
        if row is None or row["phase"] != "active" or not row["expires_at"]:
            return
        owner_run_id, owner_generation = self.store.get_owner()
        if owner_run_id != run_id or owner_generation != row["generation"]:
            return
        if datetime.fromisoformat(row["expires_at"]) > _now():
            return
        try:
            self.runtime.runner.recover()
        except Exception as exc:  # noqa: BLE001 - keep the failure receipt, never raise from status()
            self.store.fail_session(run_id, "SIMULATOR_RECOVERY_FAILED")
            return
        self.store.mark_recovered(run_id, sim_seconds=self.runtime.simulator.sim_seconds, keep_owner=True)

    def _require_owner(self, run_id: str, generation: str) -> dict:
        row = self.store.get_session(run_id)
        if row is None:
            raise SimulatorControlError("SIMULATOR_SESSION_NOT_FOUND", f"no session for run {run_id!r}")
        owner_run_id, owner_generation = self.store.get_owner()
        if owner_run_id != run_id or owner_generation != generation or row["generation"] != generation:
            raise SimulatorControlError(
                "SIMULATOR_STALE_GENERATION", f"generation {generation!r} is not the current owner"
            )
        return row

    async def recover(self, run_id: str, generation: str) -> RuntimeReceipt:
        async with self.runtime.lock:
            self._require_owner(run_id, generation)
            try:
                self.runtime.runner.recover()
            except SimulatorError as exc:
                row = self.store.fail_session(run_id, "SIMULATOR_RECOVERY_FAILED")
                raise SimulatorControlError("SIMULATOR_RECOVERY_FAILED", str(exc)) from exc
            row = self.store.mark_recovered(
                run_id, sim_seconds=self.runtime.simulator.sim_seconds, keep_owner=True
            )
            return row_to_receipt(row)

    async def renew(self, run_id: str, generation: str, ttl_seconds: int) -> RuntimeReceipt:
        async with self.runtime.lock:
            self._require_owner(run_id, generation)
            expires_at = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
            row = self.store.renew_session(run_id, ttl_seconds, expires_at=expires_at)
            return row_to_receipt(row)

    async def release(self, run_id: str, generation: str) -> None:
        async with self.runtime.lock:
            previous = self.store.get_session(run_id)
            if previous is not None and previous["generation"] == generation and previous["phase"] == "released":
                return
            row = self._require_owner(run_id, generation)
            if row["phase"] not in ("recovered", "interrupted"):
                raise SimulatorControlError(
                    "SIMULATOR_NOT_RECOVERABLE",
                    "release requires a recovered or interrupted session; never releases an active mutation",
                )
            self.store.release_session(run_id)
