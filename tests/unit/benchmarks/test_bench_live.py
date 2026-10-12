import httpx
import pytest

from aiops_its.benchmarks.its.catalog import load_benchmark_config, named_cases
from aiops_its.benchmarks.its.generator import generate_cases
from aiops_its.benchmarks.its.live import LiveDriver, LiveSettings, PreconditionError, parse_time
from aiops_its.benchmarks.its.models import AIOPS, BASELINE, RULE_BASED
from aiops_its.its.topology import default_topology_path, load_topology

SETTINGS = LiveSettings(
    backend_url="http://backend",
    simulator_url="http://sim",
    alertmanager_url="http://am",
    rca_metrics_url="http://rca/metrics",
    gateway_url="http://gw",
    actions_token="tok",
    timeout_s=120,
    settle_s=20,
)


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


@pytest.fixture(scope="module")
def named(topology):
    return {case.case_id: case for case in named_cases(load_benchmark_config(), topology)}


def driver(stack, clock, topology, settings=SETTINGS):
    client = httpx.AsyncClient(transport=httpx.MockTransport(stack.handler))
    return LiveDriver(settings, topology, client=client, clock=clock, sleep=clock.sleep, log=lambda *args: None)


def test_parse_time_handles_nanoseconds_and_z():
    assert parse_time("2026-10-05T10:00:00.123456789Z") == pytest.approx(parse_time("2026-10-05T10:00:00.123456+00:00"))
    assert parse_time(None) is None and parse_time("garbage") is None


async def test_happy_path_camera_fail(make_stack, clock, topology, named):
    stack = make_stack()
    (run,) = await driver(stack, clock, topology).run([named["camera_fail"]])

    assert run.status == "valid", run.reason
    aiops = run.verdicts[AIOPS]
    assert aiops.ranking["nga-tu-so"][0] == "CAM-02"
    assert aiops.detected_at == pytest.approx(40.0) and run.fault_at == 0
    assert aiops.notifications == 1 and aiops.incidents == 1
    assert run.verdicts[BASELINE].notifications == 1 and RULE_BASED in run.verdicts
    assert [alert.name for alert in run.alerts] == ["ITSCameraOffline"] and run.alerts[0].node_id == "CAM-02"

    outcome = run.remediation
    assert outcome.proposed and outcome.recovered and outcome.verdict_correct
    assert outcome.verified_at > outcome.approved_at >= 40
    approve = [c for c in stack.calls if c[2] == "/api/v1/actions/act-1/approve"]
    assert approve and approve[0][3]["authorization"] == "Bearer tok"

    assert run.llm.input_tokens == 1000 and run.llm.output_tokens == 200 and run.llm.calls == 1
    assert run.llm.model == "gemini/gemini-2.0-flash"
    assert "sim/scenarios/camera_fail/start" in stack.paths("POST")
    assert stack.paths("POST").count("sim/recover") >= 2  # before and after the case


async def test_mttd_timeout_is_invalid(make_stack, clock, topology, named):
    stack = make_stack(incident=False)
    settings = LiveSettings(**{**SETTINGS.__dict__, "timeout_s": 30})
    (run,) = await driver(stack, clock, topology, settings).run([named["power_fail"]])
    assert run.status == "invalid" and "MTTD" in run.reason
    assert stack.paths("POST")[-1] == "sim/recover"


async def test_only_matching_actions_are_approved(make_stack, clock, topology, named):
    stack = make_stack(proposal=("its_reset_poe_port", "CAM-01"))
    (run,) = await driver(stack, clock, topology).run([named["camera_fail"]])
    assert run.status == "valid"
    assert run.remediation.proposed is False and run.remediation.approved_at is None
    assert not stack.approved


async def test_precondition_failure_raises(make_stack, clock, topology, named):
    stack = make_stack(health={"am": 503})
    with pytest.raises(PreconditionError, match="alertmanager"):
        await driver(stack, clock, topology).run([named["power_fail"]])
    assert "sim/scenarios/power_fail/start" not in stack.paths()


async def test_generated_cases_are_skipped(make_stack, clock, topology):
    case = generate_cases(load_benchmark_config(), topology).cases[0]
    (run,) = await driver(make_stack(), clock, topology).run([case])
    assert run.status == "skipped" and "named" in run.reason
