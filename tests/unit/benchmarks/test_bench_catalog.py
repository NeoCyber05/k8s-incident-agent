from pathlib import Path

import pytest

from aiops_its.benchmarks.its.catalog import (
    BenchmarkConfigError,
    hardware_cases,
    lab_twin_topology,
    load_benchmark_config,
    named_cases,
    twin_cases,
)
from aiops_its.its.simulator.scenarios import default_scenarios_path, load_scenarios
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


@pytest.fixture(scope="module")
def config():
    return load_benchmark_config()


def test_config_defaults(config):
    assert config.repeats == 3
    assert config.step_seconds == 5
    assert "power_fail" in config.smoke
    assert config.pricing["gemini/gemini-2.5-flash"]["input"] == 0.30
    assert config.lab_inventory.name == "lab-vdt.yaml"


def test_every_named_scenario_has_metadata(config, topology):
    cases = named_cases(config, topology)
    ids = {case.case_id for case in cases}
    assert {"ups_drain", "rtsp_hang", "power_fail"} <= ids
    assert len(cases) == len(load_scenarios(default_scenarios_path()))


def test_named_case_ground_truth(config, topology):
    cases = {case.case_id: case for case in named_cases(config, topology)}
    power = cases["power_fail"]
    assert power.source == "named" and power.scenario_name == "power_fail"
    assert power.roots[0].node == "CB-01" and power.roots[0].site == "nga-tu-so"
    assert power.roots[0].alerts == frozenset({"ITSCabinetPowerFailure"})
    assert power.expect_incidents == 1 and power.symptoms_min == 2
    assert cases["rtsp_hang"].remediation.target == "CAM-05"
    assert cases["collector_down"].roots == () and cases["collector_down"].expect_alerts == {"ITSCollectorDown"}
    assert cases["ups_drain"].min_duration_s == 360
    assert cases["flapping"].max_incidents == 1


def test_missing_named_metadata_is_rejected(config, topology):
    broken = config.__class__(**{**config.__dict__, "named": {}})
    with pytest.raises(BenchmarkConfigError):
        named_cases(broken, topology)


def test_lab_twin_topology_is_simulated(config):
    twin = lab_twin_topology(config)
    assert {"CB-LAB-01", "CAM-LAB-02", "TSC-LAB-01"} <= {node.id for node in twin.nodes()}
    assert twin.sites_by_source("simulator") == ["lab-vdt"]


def test_hardware_and_twin_cases(config):
    twin = lab_twin_topology(config)
    hw = {case.case_id: case for case in hardware_cases(config, twin, ["rtsp_hang", "grid_loss"])}
    assert set(hw) == {"hw/rtsp_hang", "hw/grid_loss"}
    assert hw["hw/rtsp_hang"].injection.method == "mqtt"
    assert hw["hw/grid_loss"].injection.method == "manual"
    twins = {case.case_id: case for case in twin_cases(config, twin)}
    assert "twin/tsc_hang" in twins and twins["twin/tsc_hang"].injection is None
    assert twins["twin/tsc_hang"].remediation.action == "work_order"


def test_unknown_hardware_case_is_rejected(config):
    with pytest.raises(BenchmarkConfigError):
        hardware_cases(config, lab_twin_topology(config), ["nope"])
