import httpx
import pytest

from aiops_its.benchmarks.its.catalog import hardware_cases, lab_twin_topology, load_benchmark_config
from aiops_its.benchmarks.its.hardware import HardwareDriver
from aiops_its.benchmarks.its.live import LiveSettings, PreconditionError
from aiops_its.benchmarks.its.models import AIOPS

SETTINGS = LiveSettings(
    backend_url="http://backend",
    simulator_url="http://sim",
    alertmanager_url="http://am",
    rca_metrics_url="http://rca/metrics",
    gateway_url="http://gw",
    actions_token="tok",
    timeout_s=240,
)


@pytest.fixture(scope="module")
def config():
    return load_benchmark_config()


@pytest.fixture(scope="module")
def lab(config):
    return lab_twin_topology(config)


def lab_health(lab, **overrides):
    health = {node.id: "online" for node in lab.nodes() if node.kind != "site"}
    health.update(overrides)
    return health


def driver(stack, clock, lab, *, operator, publish=None, dry_run=False):
    client = httpx.AsyncClient(transport=httpx.MockTransport(stack.handler))
    return HardwareDriver(
        SETTINGS, lab, client=client, clock=clock, sleep=clock.sleep, log=lambda *args: None,
        input_fn=operator, publish=publish, dry_run=dry_run,
    )


async def test_manual_grid_loss(make_stack, clock, config, lab):
    stack = make_stack(site="lab-vdt", root="CB-LAB-01", alert_name="ITSCabinetPowerFailure",
                       proposal=None, node_health=lab_health(lab))
    prompts = []

    def operator(prompt):
        prompts.append(prompt)
        if "Rút adapter" in prompt:
            stack.mark_injected()
        return ""

    (case,) = hardware_cases(config, lab, ["grid_loss"])
    (run,) = await driver(stack, clock, lab, operator=operator).run([case])

    assert run.status == "valid", run.reason
    assert run.verdicts[AIOPS].ranking["lab-vdt"][0] == "CB-LAB-01"
    assert run.verdicts[AIOPS].detected_at == pytest.approx(40.0)  # from the operator's Enter
    assert any("Rút adapter" in p for p in prompts) and any("Cắm lại" in p for p in prompts)
    assert not [path for path in stack.paths() if path.startswith("sim")]


async def test_mqtt_rtsp_hang_with_relay_reset(make_stack, clock, config, lab):
    stack = make_stack(site="lab-vdt", root="CAM-LAB-02", proposal=("its_reset_poe_port", "CAM-LAB-02"),
                       node_health=lab_health(lab))
    published = []

    def publish(target, fault):
        published.append((target, fault))
        stack.mark_injected()

    (case,) = hardware_cases(config, lab, ["rtsp_hang"])
    (run,) = await driver(stack, clock, lab, operator=lambda prompt: "", publish=publish).run([case])

    assert published == [("CAM-LAB-02", "hang")]
    assert run.status == "valid" and run.remediation.recovered and run.remediation.verdict_correct


async def test_unhealthy_lab_can_be_skipped(make_stack, clock, config, lab):
    stack = make_stack(site="lab-vdt", root="CB-LAB-01", node_health=lab_health(lab, **{"CB-LAB-01": "offline"}))
    (case,) = hardware_cases(config, lab, ["grid_loss"])
    (run,) = await driver(stack, clock, lab, operator=lambda prompt: "skip").run([case])
    assert run.status == "skipped" and "CB-LAB-01" in run.reason


async def test_dry_run_never_blocks(make_stack, clock, config, lab):
    stack = make_stack(site="lab-vdt")

    def operator(prompt):
        raise AssertionError("dry-run must not wait for the operator")

    cases = hardware_cases(config, lab, ["rtsp_hang", "grid_loss", "tsc_phase_fault"])
    runs = await driver(stack, clock, lab, operator=operator, dry_run=True).run(cases)
    assert [run.status for run in runs] == ["skipped"] * 3 and runs[0].reason == "dry-run"
    assert stack.calls == []


async def test_mqtt_case_requires_publisher(make_stack, clock, config, lab):
    stack = make_stack(site="lab-vdt", node_health=lab_health(lab))
    with pytest.raises(PreconditionError, match="LAB_DEMO_MQTT_PASSWORD"):
        await driver(stack, clock, lab, operator=lambda prompt: "").run(hardware_cases(config, lab, ["rtsp_hang"]))


async def test_gateway_health_is_checked(make_stack, clock, config, lab):
    stack = make_stack(site="lab-vdt", health={"gw": 503}, node_health=lab_health(lab))
    with pytest.raises(PreconditionError, match="field gateway"):
        await driver(stack, clock, lab, operator=lambda prompt: "").run(hardware_cases(config, lab, ["grid_loss"]))
