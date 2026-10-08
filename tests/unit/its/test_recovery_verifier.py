from __future__ import annotations

import pytest

from aiops_its.actions.domain import ActionProposalSource, ActionRequest, ActionRisk, TargetRef
from aiops_its.actions.executors.base import ExecutorResult
from aiops_its.its.live import LiveFieldState
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.its.verification import ItsRecoveryVerifier


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


def _request(device_id: str = "CAM-01") -> ActionRequest:
    target = TargetRef(
        cluster="its-field",
        namespace="nga-tu-so",
        resource_kind="Camera",
        resource_name=device_id,
    )
    return ActionRequest.create(
        action_name="its_reset_poe_port",
        action_version="1",
        arguments={"device_id": device_id},
        target=target,
        target_summary=f"nga-tu-so/{device_id}",
        source=ActionProposalSource.RCA_REPORT,
        source_correlation_ids={},
        reason="test",
        expected_impact="test",
        risk=ActionRisk.MEDIUM,
        blast_radius="test",
        planned_verification="test",
        rollback_guidance="test",
        idempotency_key="idemp-test",
    )


UP = {
    "CAM-01": {
        "its_device_up": 1,
        "its_camera_bitrate_kbps": 4000,
        "its_camera_bitrate_baseline_kbps": 4096,
        "its_camera_frame_drop_ratio": 0.0,
    },
    "SW-01": {"its_switch_up": 1},
    "CB-01": {
        "its_cabinet_power_supply_ok": 1,
        "its_cabinet_ups_battery_ratio": 1.0,
        "its_cabinet_temperature_celsius": 36,
        "its_cabinet_fan_rpm": 2400,
    },
}
DOWN = {**UP, "CAM-01": {"its_device_up": 0}}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def stamped_live(samples, observed_at):
    """A ``LiveFieldState`` where every metric of every node carries the same raw measurement timestamp."""
    measured_at = {
        node_id: {metric: float(observed_at) for metric in metrics} for node_id, metrics in samples.items()
    }
    return LiveFieldState(samples, measured_at=measured_at)


def _verifier(topology, states, clock, **kwargs):
    sequence = list(states)

    async def live_query(url, *, site_id=None):
        state = sequence.pop(0) if len(sequence) > 1 else sequence[0]
        if isinstance(state, Exception):
            raise state
        if isinstance(state, LiveFieldState):
            return state
        return LiveFieldState(state)

    return ItsRecoveryVerifier(
        "http://prom",
        topology=topology,
        live_query=live_query,
        timeout_seconds=20,
        interval_seconds=5,
        required_consecutive=2,
        sleep=clock.sleep,
        clock=clock,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_succeeds_after_consecutive_online_samples(topology):
    clock = Clock()
    verifier = _verifier(topology, [DOWN, UP, UP], clock)
    result = await verifier.verify(_request(), ExecutorResult(changed=True, output={"recovered": True}))
    assert result.conclusive and result.succeeded
    assert any("CAM-01" in line and "online" in line for line in result.evidence)


@pytest.mark.asyncio
async def test_fails_when_device_stays_offline(topology):
    clock = Clock()
    verifier = _verifier(topology, [DOWN], clock)
    result = await verifier.verify(_request(), ExecutorResult(changed=True, output={}))
    assert result.conclusive and not result.succeeded
    assert "offline" in result.evidence[0]


@pytest.mark.asyncio
async def test_executor_reporting_not_recovered_fails_fast(topology):
    clock = Clock()
    verifier = _verifier(topology, [UP], clock)
    result = await verifier.verify(_request(), ExecutorResult(changed=True, output={"recovered": False}))
    assert result.conclusive and not result.succeeded
    assert clock.now == 0.0


@pytest.mark.asyncio
async def test_inconclusive_when_prometheus_unreachable(topology):
    clock = Clock()
    verifier = _verifier(topology, [RuntimeError("down")], clock)
    result = await verifier.verify(_request(), ExecutorResult(changed=True, output={}))
    assert not result.conclusive


@pytest.mark.asyncio
async def test_repeated_sample_cannot_prove_recovery(topology):
    """Two consecutive online reads of the SAME underlying measurement are not two confirmations."""
    clock = Clock()
    verifier = _verifier(topology, [stamped_live(UP, 100), stamped_live(UP, 100)], clock)
    verdict = await verifier.verify(_request(), ExecutorResult(changed=True, output={}))
    assert verdict.succeeded is False


@pytest.mark.asyncio
async def test_distinct_measurements_still_prove_recovery(topology):
    """Sanity check: genuinely new measurements (different raw timestamps) still succeed."""
    clock = Clock()
    verifier = _verifier(topology, [stamped_live(UP, 100), stamped_live(UP, 105)], clock)
    verdict = await verifier.verify(_request(), ExecutorResult(changed=True, output={"recovered": True}))
    assert verdict.conclusive and verdict.succeeded
