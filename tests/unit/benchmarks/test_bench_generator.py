import pytest
from dataclasses import replace

from aiops_its.benchmarks.its.catalog import BenchmarkConfigError, load_benchmark_config, select_cases
from aiops_its.benchmarks.its.generator import TEMPLATES, generate_cases
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.simulator.scenarios import STEP_ACTIONS, Scenario, ScenarioRunner, ScenarioStep
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


@pytest.fixture(scope="module")
def config():
    return load_benchmark_config()


@pytest.fixture(scope="module")
def suite(config, topology):
    return generate_cases(config, topology, seed=2026)


def by_template(suite, template):
    return [case for case in suite.cases if case.case_id.startswith(f"gen/{template}/")]


def test_reset_poe_port_is_a_scenario_step(topology):
    assert "reset_poe_port" in STEP_ACTIONS
    simulator = FieldSimulator(topology, seed=1)
    steps = (
        ScenarioStep(at=0, action="device_fail", target="CAM-01", params={"mode": "poe_hang"}),
        ScenarioStep(at=10, action="reset_poe_port", target="CAM-01"),
    )
    runner = ScenarioRunner(simulator, {"blip": Scenario(name="blip", title="blip", steps=steps)})
    runner.start("blip")
    assert not simulator.device_up("CAM-01")
    simulator.advance(10)
    runner.tick()
    assert simulator.device_up("CAM-01")


def test_every_configured_template_exists(config):
    assert set(config.templates) == set(TEMPLATES)


def test_generation_is_deterministic(config, topology, suite):
    again = generate_cases(config, topology, seed=2026)
    assert [case.case_id for case in again.cases] == [case.case_id for case in suite.cases]
    assert [case.steps for case in again.cases] == [case.steps for case in suite.cases]
    other = generate_cases(config, topology, seed=7)
    assert [case.steps for case in other.cases] != [case.steps for case in suite.cases]


def test_case_ids_are_unique_and_targets_exist(suite, topology):
    ids = [case.case_id for case in suite.cases]
    assert len(ids) == len(set(ids))
    assert len(ids) > 100
    for case in suite.cases:
        assert case.source == "generated"
        for step in case.steps:
            assert step.target is None or step.target in topology
        for root in case.roots:
            assert root.node in topology and root.site == topology.site_of(root.node)


def test_stratified_sampling_covers_every_device_type(suite, topology):
    targets = {case.roots[0].node for case in by_template(suite, "device_poe_hang")}
    types = {topology.node(node).device_type for node in targets}
    assert types == {node.device_type for node in topology.devices() if node.type_spec.poe_watts > 0 and 'reset_poe_port' in node.type_spec.allowed_actions}


def test_poe_hang_and_hardware_fault_remediation(suite, topology):
    hang = by_template(suite, "device_poe_hang")[0]
    assert hang.remediation.action == "reset_poe_port" and hang.remediation.expect_recovered
    hard = by_template(suite, "device_hardware_fault")[0]
    assert hard.remediation.expect_recovered is False
    node = topology.node(hard.roots[0].node)
    expected = "ITSCameraOffline" if node.family == "ip_camera" else "ITSDeviceOffline"
    assert hard.roots[0].alerts == frozenset({expected})


def test_camera_family_cases_include_traffic_and_anpr_types(config, topology):
    from aiops_its.benchmarks.its.generator import offline_alert

    assert offline_alert(topology.node("TRAFFIC_CAMERA-01")) == frozenset({"ITSCameraOffline"})
    assert offline_alert(topology.node("ANPR-01")) == frozenset({"ITSCameraOffline"})
    assert offline_alert(topology.node("TSC-01")) == frozenset({"ITSDeviceOffline"})

    lens_config = replace(config, templates=("lens_degrade",), sample_per_template=1000)
    lens_cases = generate_cases(lens_config, topology, seed=2026).cases
    lens_types = {topology.node(case.steps[0].target).device_type for case in lens_cases}
    assert {"camera", "traffic_camera", "anpr_camera"} <= lens_types
    assert all(topology.node(case.steps[0].target).family == "ip_camera" for case in lens_cases)


def test_multi_root_and_no_root_expectations(suite):
    concurrent = by_template(suite, "concurrent_sites")[0]
    assert len(concurrent.roots) == 2 and concurrent.roots[0].site != concurrent.roots[1].site
    assert concurrent.expect_incidents == 2
    same_cabinet = by_template(suite, "same_cabinet_independent")[0]
    assert len(same_cabinet.roots) == 2
    assert all(root.node.split("-")[0] not in ("CB", "SW") for root in same_cabinet.roots)
    blip = by_template(suite, "transient_blip")[0]
    assert blip.roots == () and blip.expect_incidents == 0
    assert [step.action for step in blip.steps] == ["device_fail", "reset_poe_port"]
    assert 10 <= blip.steps[1].at <= 20
    flap = by_template(suite, "flapping")[0]
    assert flap.roots == () and flap.max_incidents == 1


def test_same_site_independent_uses_the_other_uplink(suite, topology):
    cases = by_template(suite, "same_site_independent")
    assert {case.roots[0].node for case in cases} == {"FIBER-MD-01", "LTE-MD-01"}
    for case in cases:
        uplink, device = case.roots
        assert uplink.node not in topology.ancestors(device.node)


def test_slow_cascades_keep_running(suite, topology):
    drain = by_template(suite, "ups_drain")[0]
    assert drain.min_duration_s > 200
    assert drain.horizon_s >= drain.min_duration_s + 300
    out_of_order = by_template(suite, "out_of_order")
    assert {case.steps[-1].at for case in out_of_order} == {30.0, 45.0, 90.0}


def test_collector_stall_has_no_node(suite):
    (case,) = by_template(suite, "collector_stall")
    assert case.roots == () and case.expect_alerts == frozenset({"ITSCollectorDown"})


def test_select_suites(config, topology):
    smoke = select_cases(config, topology, "smoke")
    assert [case.case_id for case in smoke.cases] == list(config.smoke) and smoke.repeats == 1
    named = select_cases(config, topology, "named")
    assert {case.case_id for case in named.cases} == set(config.named)
    assert len(named.cases) == len(config.named) and named.repeats == config.repeats
    full = select_cases(config, topology, "full")
    sources = {case.source for case in full.cases}
    assert sources == {"named", "generated", "twin"}
    hardware = select_cases(config, topology, "hardware", hardware_names=["rtsp_hang"])
    assert [case.case_id for case in hardware.cases] == ["hw/rtsp_hang"] and hardware.repeats == 1


def test_select_filters(config, topology):
    timing = select_cases(config, topology, "full", categories=["timing"])
    assert timing.cases and {case.category for case in timing.cases} == {"timing"}
    picked = select_cases(config, topology, "full", scenarios=["power_fail", "gen/uplink_cut"])
    ids = [case.case_id for case in picked.cases]
    assert "power_fail" in ids and all(i == "power_fail" or i.startswith("gen/uplink_cut/") for i in ids)
    with pytest.raises(BenchmarkConfigError):
        select_cases(config, topology, "named", scenarios=["does_not_exist"])
    with pytest.raises(BenchmarkConfigError):
        select_cases(config, topology, "nope")
