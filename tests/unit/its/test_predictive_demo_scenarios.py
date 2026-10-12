import pytest

from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.simulator.scenarios import (
    ScenarioRunner,
    default_scenarios_path,
    load_scenarios,
)
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


def test_thermal_ramp_validation(topology):
    simulator = FieldSimulator(topology, seed=117)

    # Unknown cabinet
    with pytest.raises(ValueError, match="is not a known cabinet"):
        simulator.thermal_ramp("CB-UNKNOWN", rate_c_per_minute=2.0, ceiling_c=70.0)

    # Non-positive rate
    with pytest.raises(ValueError, match="must be finite and positive"):
        simulator.thermal_ramp("CB-01", rate_c_per_minute=0.0, ceiling_c=70.0)
    with pytest.raises(ValueError, match="must be finite and positive"):
        simulator.thermal_ramp("CB-01", rate_c_per_minute=-1.5, ceiling_c=70.0)

    # Ceiling below current temperature
    current_temp = simulator.state.cabinets["CB-01"].temperature
    with pytest.raises(ValueError, match="strictly greater than current temperature"):
        simulator.thermal_ramp("CB-01", rate_c_per_minute=2.0, ceiling_c=current_temp - 5.0)


def test_thermal_ramp_gradual_increase_and_fan_stays_ok(topology):
    simulator = FieldSimulator(topology, seed=117)

    initial_temp = simulator.state.cabinets["CB-01"].temperature
    # Start ramp at 2.0 °C / min towards 70 °C
    simulator.thermal_ramp("CB-01", rate_c_per_minute=2.0, ceiling_c=70.0)

    # Immediately after injection: no temperature jump
    assert simulator.state.cabinets["CB-01"].temperature == initial_temp
    # Fan is still ok
    assert simulator.state.cabinets["CB-01"].fan_ok is True
    # Downstream devices are still up
    assert simulator.device_up("CAM-01") is True
    assert simulator.device_up("CAM-02") is True

    # Advance 60 seconds -> temperature should rise by approx 2.0 °C
    simulator.advance(60.0)
    temp_after_1m = simulator.state.cabinets["CB-01"].temperature
    assert temp_after_1m == pytest.approx(initial_temp + 2.0, abs=0.1)
    assert simulator.state.cabinets["CB-01"].fan_ok is True

    # Advance another 120 seconds (2 mins) -> +4.0 °C
    simulator.advance(120.0)
    assert simulator.state.cabinets["CB-01"].temperature == pytest.approx(
        temp_after_1m + 4.0, abs=0.1
    )


def test_thermal_ramp_stops_at_ceiling(topology):
    simulator = FieldSimulator(topology, seed=117)

    initial_temp = simulator.state.cabinets["CB-01"].temperature
    ceiling = initial_temp + 5.0
    simulator.thermal_ramp("CB-01", rate_c_per_minute=10.0, ceiling_c=ceiling)

    # Advance 60 seconds at 10 °C/min -> would be +10 °C without ceiling, but capped at ceiling
    simulator.advance(60.0)
    assert simulator.state.cabinets["CB-01"].temperature == pytest.approx(ceiling, abs=0.01)


def test_thermal_ramp_recovery_clears_ramp_and_cools_down(topology):
    simulator = FieldSimulator(topology, seed=117)

    initial_temp = simulator.state.cabinets["CB-01"].temperature
    simulator.thermal_ramp("CB-01", rate_c_per_minute=6.0, ceiling_c=70.0)
    simulator.advance(60.0)
    heated_temp = simulator.state.cabinets["CB-01"].temperature
    assert heated_temp > initial_temp

    # Recover simulator
    simulator.recover()
    assert simulator.state.cabinets["CB-01"].thermal_ramp is None

    # Advance and verify cooling towards baseline
    simulator.advance(60.0)
    temp_after_cool = simulator.state.cabinets["CB-01"].temperature
    assert temp_after_cool < heated_temp


def test_thermal_forecast_catalog_scenario(topology):
    catalog = load_scenarios(default_scenarios_path())
    assert "thermal_forecast" in catalog
    simulator = FieldSimulator(topology, seed=117)

    initial_temp = simulator.state.cabinets["CB-01"].temperature
    runner = ScenarioRunner(simulator, catalog)
    runner.start("thermal_forecast")

    assert simulator.state.cabinets["CB-01"].thermal_ramp is not None
    simulator.advance(60.0)
    assert simulator.state.cabinets["CB-01"].temperature > initial_temp
