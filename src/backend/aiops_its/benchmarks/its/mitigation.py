"""Simulated mitigation execution and telemetry-based recovery verification.

Simulator truth is used only to score collateral damage. Recovery requires
affected devices to report up and their nodes/roots to have no active alarms.
Work orders leave physical state unchanged; type and target are scored elsewhere.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from aiops_its.benchmarks.its.iot2 import affected_devices
from aiops_its.benchmarks.its.models import BenchmarkCase, MitigationOutcome
from aiops_its.benchmarks.its.offline import SimRun
from aiops_its.benchmarks.its.rules import RuleSpec
from aiops_its.benchmarks.its.taxonomy import MITIGATION_ACTIONS, WORK_ORDER
from aiops_its.its.simulator.engine import SimulatorError
from aiops_its.its.topology import Topology

REBOOT_DOWNTIME_S = 60.0
VERIFY_WINDOW_S = 120.0
Chooser = Callable[[SimRun], Awaitable[tuple[str, str]]]


class ToolError(ValueError):
    """A malformed or disallowed tool call, counted against action validity."""


def execute(
    run: SimRun, action: str, target: str, *, downtime_s: float = REBOOT_DOWNTIME_S,
) -> dict[str, Any]:
    """Validate and execute one of the four benchmark actions in the simulator."""
    if not isinstance(action, str) or action not in MITIGATION_ACTIONS:
        raise ToolError(f"unknown action {action!r}; choose one of {MITIGATION_ACTIONS}")
    if not isinstance(target, str):
        raise ToolError("target must be a node id")
    node = run.topology.get(target)
    if node is None:
        raise ToolError(f"unknown target {target!r}")
    if action == WORK_ORDER:
        return {"action": action, "target": target, "status": "field work order created"}
    try:
        if action == "switch_uplink_failover":
            if node.kind != "site":
                raise ToolError("switch_uplink_failover targets a site id")
            return run.simulator.switch_uplink_failover(target)
        if node.kind != "device":
            raise ToolError(f"{action} targets a device id")
        # Simulator enforces device-type allowed_actions and PoE capability.
        return getattr(run.simulator, action)(target, downtime_s=downtime_s)
    except SimulatorError as exc:
        raise ToolError(str(exc)) from exc


def healthy_devices(run: SimRun) -> frozenset[str]:
    """Capture simulator truth for collateral-damage scoring only."""
    return frozenset(
        device.id for device in run.simulator.topology.devices()
        if run.simulator.device_up(device.id)
    )


def verify(
    run: SimRun, case: BenchmarkCase, actions: Sequence[tuple[str, str, float]],
    healthy_before: frozenset[str], *, window_s: float = VERIFY_WINDOW_S,
) -> MitigationOutcome:
    """Advance through recovery and retain every collateral outage, even transient ones."""
    affected = affected_devices(case, run.topology)
    watched = affected | {root.node for root in case.roots}
    outside = healthy_before - affected
    harmed = {node for node in outside if not run.simulator.device_up(node)}
    end = run.now + window_s
    while run.now < end:
        run.tick()
        harmed.update(node for node in outside if not run.simulator.device_up(node))
    reporting_up = {
        sample.labels.get("device_id") for sample in run.store.instant("its_device_up")
        if sample.value == 1
    }
    alarmed = {alert.node_id for alert in run.evaluator.alerts() if alert.resolved_at is None}
    healthy = bool(actions) and bool(affected) and affected <= reporting_up and not (watched & alarmed)
    return MitigationOutcome(
        actions=tuple((action, target) for action, target, _ in actions),
        executed_at=actions[0][2] if actions else None,
        verified_at=run.now,
        verified_healthy=healthy,
        side_effect_nodes=tuple(sorted(harmed)),
    )


async def replay_mitigation(
    case: BenchmarkCase, topology: Topology, specs: Mapping[str, RuleSpec], *,
    step_seconds: float, warmup_seconds: float, seed: int, decision_at: float,
    choose: Chooser, window_s: float = VERIFY_WINDOW_S,
    downtime_s: float = REBOOT_DOWNTIME_S,
) -> MitigationOutcome:
    """Replay the same seed/timing into an isolated run before invoking the chooser."""
    run = SimRun(
        case, topology, dict(specs), step_seconds=step_seconds,
        warmup_seconds=warmup_seconds, seed=seed,
    )
    while run.now < decision_at:
        run.tick()
    action, target = await choose(run)
    before = healthy_devices(run)
    try:
        execute(run, action, target, downtime_s=downtime_s)
    except ToolError:
        return MitigationOutcome(actions=((action, target),), verified_healthy=False, invalid=True)
    return verify(run, case, [(action, target, run.now)], before, window_s=window_s)
