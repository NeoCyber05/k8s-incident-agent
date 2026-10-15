from copy import deepcopy
from dataclasses import replace

import pytest

from aiops_its.benchmarks.its.mitigation import (
    ToolError, execute, healthy_devices, replay_mitigation, verify,
)
from aiops_its.benchmarks.its.offline import SimRun
from aiops_its.benchmarks.its.models import TelemetryGap
from aiops_its.benchmarks.its.rules import load_rule_specs
from aiops_its.benchmarks.its.taxonomy import WORK_ORDER
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.benchmarks.iot2_fixtures import CAM, NEIGHBOUR, camera_hang_case, quiet_case


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile="small")


def _run(topology, case):
    run = SimRun(case, topology, load_rule_specs(), step_seconds=5, warmup_seconds=30, seed=3)
    while run.now < run.fault_at + 60:
        run.tick()
    return run


def test_poe_reset_recovers_and_is_verified(topology):
    case = camera_hang_case(topology)
    run = _run(topology, case)
    before = healthy_devices(run)
    assert CAM not in before and NEIGHBOUR in before
    executed_at = run.now
    execute(run, "reset_poe_port", CAM)
    assert not run.simulator.device_up(CAM)
    outcome = verify(run, case, [("reset_poe_port", CAM, executed_at)], before)
    assert outcome.verified_healthy is True
    assert outcome.side_effect_nodes == ()
    assert outcome.executed_at == executed_at
    assert outcome.verified_at == executed_at + 120


def test_rebooting_healthy_neighbour_records_transient_side_effect(topology):
    case = camera_hang_case(topology)
    run = _run(topology, case)
    before = healthy_devices(run)
    execute(run, "reboot_device", NEIGHBOUR)
    outcome = verify(run, case, [("reboot_device", NEIGHBOUR, run.now)], before)
    assert outcome.verified_healthy is False
    assert run.simulator.device_up(NEIGHBOUR)
    assert outcome.side_effect_nodes == (NEIGHBOUR,)


@pytest.mark.parametrize("action,target", [
    ("reboot_device", "NOPE"), ("switch_uplink_failover", CAM), ("format_disk", CAM),
])
def test_invalid_calls_raise_tool_error_without_mutation(topology, action, target):
    run = _run(topology, camera_hang_case(topology))
    before = deepcopy(run.simulator.state)
    with pytest.raises(ToolError):
        execute(run, action, target)
    assert run.simulator.state == before


def test_device_actions_reject_infrastructure_targets(topology):
    run = _run(topology, camera_hang_case(topology))
    for action in ("reboot_device", "reset_poe_port"):
        with pytest.raises(ToolError):
            execute(run, action, topology.site_of(CAM))


def test_work_order_does_not_change_physical_state(topology):
    case = camera_hang_case(topology)
    run = _run(topology, case)
    before = deepcopy(run.simulator.state)
    result = execute(run, WORK_ORDER, CAM)
    assert result["action"] == WORK_ORDER and result["target"] == CAM
    assert run.simulator.state == before
    outcome = verify(run, case, [(WORK_ORDER, CAM, run.now)], healthy_devices(run))
    assert outcome.verified_healthy is False


def test_no_action_and_no_affected_devices_do_not_claim_recovery(topology):
    case = quiet_case()
    run = _run(topology, case)
    outcome = verify(run, case, [], healthy_devices(run))
    assert outcome.verified_healthy is False
    assert outcome.executed_at is None and outcome.actions == ()


def test_short_verification_window_cannot_claim_reboot_recovery(topology):
    case = camera_hang_case(topology)
    run = _run(topology, case)
    before = healthy_devices(run)
    execute(run, "reset_poe_port", CAM)
    outcome = verify(run, case, [("reset_poe_port", CAM, run.now)], before, window_s=30)
    assert outcome.verified_healthy is False


def test_missing_device_up_samples_cannot_claim_physical_recovery(topology):
    case = replace(camera_hang_case(topology), telemetry_gaps=(
        TelemetryGap(CAM, 60, 300, "its_device_up", "device_id"),
    ))
    run = _run(topology, case)
    before = healthy_devices(run)
    execute(run, "reset_poe_port", CAM)
    outcome = verify(run, case, [("reset_poe_port", CAM, run.now)], before)
    assert run.simulator.device_up(CAM)
    assert outcome.verified_healthy is False


def test_site_failover_action_is_accepted_for_site_target(topology):
    run = _run(topology, quiet_case())
    result = execute(run, "switch_uplink_failover", topology.site_of(CAM))
    assert result["action"] == "switch_uplink_failover"


def test_nonfinite_restart_duration_is_tool_error(topology):
    run = _run(topology, camera_hang_case(topology))
    with pytest.raises(ToolError):
        execute(run, "reboot_device", CAM, downtime_s=float("nan"))


async def test_replay_reaches_same_observable_state_and_outcome(topology):
    case = camera_hang_case(topology)
    original = _run(topology, case)
    expected_alerts = original.evaluator.alerts()
    expected_up = original.store.instant("its_device_up")

    async def choose(run):
        assert run.now == original.now
        assert run.evaluator.alerts() == expected_alerts
        assert run.store.instant("its_device_up") == expected_up
        return "reset_poe_port", CAM

    kwargs = dict(step_seconds=5, warmup_seconds=30, seed=3,
                  decision_at=original.now, choose=choose)
    a = await replay_mitigation(case, topology, load_rule_specs(), **kwargs)
    b = await replay_mitigation(case, topology, load_rule_specs(), **kwargs)
    assert a == b
    assert a.verified_healthy is True and a.actions == (("reset_poe_port", CAM),)
    assert not original.simulator.device_up(CAM)


async def test_invalid_replay_is_scored_invalid(topology):
    case = camera_hang_case(topology)

    async def choose(run):
        return "format_disk", CAM

    outcome = await replay_mitigation(
        case, topology, load_rule_specs(), step_seconds=5, warmup_seconds=30,
        seed=3, decision_at=90, choose=choose,
    )
    assert outcome.invalid is True and outcome.verified_healthy is False
    assert outcome.actions == (("format_disk", CAM),)
