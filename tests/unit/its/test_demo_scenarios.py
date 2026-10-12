"""Physical-world semantics for the Task 6 IoT demo narratives.

Exercises the real ``FieldSimulator`` (never asserting wall-clock pipeline
latency) plus the ``LiveFieldState``/``score_node`` public contracts that
classify device health, to pin down the exact behaviour the
``config/lab/suites/iot-demo.yaml`` scenario explanations describe:

* I01 (power_ups_cascade): UPS buffers a grid loss for a bounded time, then
  every device behind the cabinet drops together.
* I04 (water_level_rise): an ``environment``-meaning metric breaching its
  critical threshold is a real-world hazard, not a broken sensor -- it must
  never lower device health or availability.
* I05 (sensor_sample_stuck): a held sample keeps its value constant while
  ``data_age_seconds`` keeps growing; a genuinely fresh reading does not.
* I06 (collector_gap): a stalled collector never fabricates "every device
  lost power" -- the simulator's own device truth is untouched.
"""

from __future__ import annotations

import pytest

from aiops_its.its.collector.sources import SimulatorSource
from aiops_its.its.health import FieldTrends, score_node
from aiops_its.its.live import LiveFieldState, device_metric_key
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.simulator.scenarios import (
    ScenarioRunner,
    default_scenarios_path,
    load_scenarios,
    validate_against_topology,
)
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture
def topology():
    return load_topology(default_topology_path())


@pytest.fixture
def catalog():
    return load_scenarios(default_scenarios_path())


# ---------------------------------------------------------------------------
# I01 power_ups_cascade: UPS buffers the outage, then cascades.
# ---------------------------------------------------------------------------


def test_ups_prevents_immediate_camera_outage(topology):
    simulator = FieldSimulator(topology, seed=101)
    simulator.grid_off("CB-01", ups_remaining_ratio=0.05)
    assert simulator.device_up("CAM-01")
    simulator.advance(61)
    assert not simulator.device_up("CAM-01")


def test_power_ups_cascade_scenario_matches_the_catalog_expectation(topology, catalog):
    simulator = FieldSimulator(topology, seed=101)
    validate_against_topology(catalog, simulator)
    runner = ScenarioRunner(simulator, catalog)
    runner.start("power_fail")

    # UPS capacity is 20 minutes (1200s); a 5% remaining ratio is ~60s of
    # real buffer, not an immediate outage.
    cabinet = simulator.state.cabinets["CB-01"]
    assert cabinet.ups_capacity_s == pytest.approx(1200.0)
    remaining_before_exhaustion = cabinet.ups_remaining_s
    assert remaining_before_exhaustion == pytest.approx(60.0)

    simulator.advance(remaining_before_exhaustion - 1)
    assert simulator.device_up("CAM-01")
    simulator.advance(2)
    assert not simulator.device_up("CAM-01")
    # CB-02's fleet is never touched by CB-01's own outage.
    assert simulator.device_up("CAM-03")


# ---------------------------------------------------------------------------
# I04 water_level_rise: an environment-meaning breach is a hazard, not a
# broken sensor -- health/availability must never be lowered by it.
# ---------------------------------------------------------------------------


def test_water_level_rise_scenario_breaches_critical_without_marking_device_unhealthy(
    topology, catalog
):
    simulator = FieldSimulator(topology, seed=115)
    validate_against_topology(catalog, simulator)
    runner = ScenarioRunner(simulator, catalog)
    runner.start("water_level_rise")

    def water_level():
        reading = next(
            item
            for item in simulator.snapshot(now=simulator.sim_seconds).devices
            if item.device_id == "WATER_LEVEL-01"
        )
        return reading

    before = water_level()
    assert before.metrics["water_level_m"] < 0.3
    assert before.up is True

    simulator.advance(60)
    runner.tick()
    after = water_level()
    assert after.metrics["water_level_m"] > 0.6  # catalog critical threshold
    # The sensor itself never goes offline just because the environment it
    # is measuring became dangerous.
    assert after.up is True

    live = LiveFieldState(
        {
            "WATER_LEVEL-01": {
                "its_device_up": 1,
                device_metric_key("water_level_m"): after.metrics["water_level_m"],
                device_metric_key("data_age_seconds"): after.metrics["data_age_seconds"],
                device_metric_key("reference_error_pct"): after.metrics["reference_error_pct"],
            }
        }
    )
    health, reasons = live.health(topology, "WATER_LEVEL-01")
    assert health == "online"
    assert reasons == []

    score = score_node(topology, live, FieldTrends({}), "WATER_LEVEL-01")
    assert score.score == 100
    assert all(component.key != "metric:water_level_m" for component in score.components)


def test_environment_metric_breach_never_degrades_or_scores_device_health():
    """Regression test for the health/score public contract (Task 6 review item).

    An ``environment``-meaning metric past its critical threshold must never
    report a degraded node, and must never contribute a scored component --
    only ``device_health`` metrics do either of those things.
    """

    from tests.unit.its.catalog_doc import document, topology as catalog_topology

    doc = document()
    doc["device_types"]["water_level"] = {
        "label_vi": "Cảm biến mực nước",
        "icon": "gauge",
        "poe_watts": 0,
        "allowed_actions": [],
        "metrics": [
            {
                "key": "water_level_m",
                "label_vi": "Mực nước",
                "unit": "m",
                "direction": "above",
                "warning": 0.3,
                "critical": 0.6,
                "meaning": "environment",
            }
        ],
    }
    doc["devices"]["WL-1"] = {"type": "water_level"}
    doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"][3] = "WL-1"
    topo = catalog_topology(doc)

    live = LiveFieldState(
        {"WL-1": {"its_device_up": 1, device_metric_key("water_level_m"): 1.5}}
    )
    health, reasons = live.health(topo, "WL-1")
    assert health == "online"
    assert reasons == []

    score = score_node(topo, live, FieldTrends({}), "WL-1")
    assert score.grade != "poor"
    assert all(component.key != "metric:water_level_m" for component in score.components)


# ---------------------------------------------------------------------------
# I05 sensor_sample_stuck: a held sample stays constant while its age grows;
# a genuinely fresh reading does not.
# ---------------------------------------------------------------------------


def test_sensor_sample_stuck_scenario_ages_data_while_value_is_held(topology, catalog):
    simulator = FieldSimulator(topology, seed=116)
    validate_against_topology(catalog, simulator)
    runner = ScenarioRunner(simulator, catalog)
    runner.start("sensor_sample_stuck")

    def reading():
        return next(
            item
            for item in simulator.snapshot(now=simulator.sim_seconds).devices
            if item.device_id == "TEMPERATURE_HUMIDITY-01"
        )

    first = reading()
    simulator.advance(150)
    runner.tick()
    second = reading()
    simulator.advance(160)  # crosses the 300s critical data_age_seconds threshold
    runner.tick()
    third = reading()

    assert first.metrics["temperature_c"] == second.metrics["temperature_c"] == third.metrics["temperature_c"]
    assert second.metrics["data_age_seconds"] == pytest.approx(150.0)
    assert third.metrics["data_age_seconds"] == pytest.approx(310.0)
    assert third.metrics["data_age_seconds"] > 300.0  # catalog critical threshold


def test_genuinely_fresh_reading_keeps_data_age_low(topology):
    simulator = FieldSimulator(topology, seed=9)

    def age():
        reading = next(
            item
            for item in simulator.snapshot(now=simulator.sim_seconds).devices
            if item.device_id == "TEMPERATURE_HUMIDITY-01"
        )
        return reading.metrics["data_age_seconds"]

    for _ in range(5):
        simulator.advance(50)
        assert age() <= 5.0  # the catalog's sim_normal range for data_age_seconds


def test_missing_metric_profile_omits_the_metric_never_defaults_to_zero(topology):
    simulator = FieldSimulator(topology, seed=9)
    simulator.metric_profile("TEMPERATURE_HUMIDITY-01", "temperature_c", mode="missing")
    simulator.advance(42)

    reading = next(
        item
        for item in simulator.snapshot(now=simulator.sim_seconds).devices
        if item.device_id == "TEMPERATURE_HUMIDITY-01"
    )
    assert "temperature_c" not in reading.metrics
    assert reading.metrics["data_age_seconds"] == pytest.approx(42.0)


def test_clearing_a_metric_profile_restores_a_fresh_baseline(topology):
    simulator = FieldSimulator(topology, seed=9)
    simulator.metric_profile("TEMPERATURE_HUMIDITY-01", "temperature_c", mode="stuck")
    simulator.advance(500)
    stuck = next(
        item
        for item in simulator.snapshot(now=simulator.sim_seconds).devices
        if item.device_id == "TEMPERATURE_HUMIDITY-01"
    )
    assert stuck.metrics["data_age_seconds"] == pytest.approx(500.0)

    simulator.metric_profile("TEMPERATURE_HUMIDITY-01", "temperature_c", mode="clear")
    resolved = next(
        item
        for item in simulator.snapshot(now=simulator.sim_seconds).devices
        if item.device_id == "TEMPERATURE_HUMIDITY-01"
    )
    assert "temperature_c" in resolved.metrics
    assert resolved.metrics["data_age_seconds"] <= 5.0


# ---------------------------------------------------------------------------
# I06 collector_gap: a stalled collector changes *freshness*, never device
# ground truth -- it must not be read as "every device lost power".
# ---------------------------------------------------------------------------


def test_collector_gap_never_claims_every_device_lost_power(topology, catalog):
    simulator = FieldSimulator(topology, seed=108)
    validate_against_topology(catalog, simulator)
    before_up = {item.device_id: item.up for item in simulator.snapshot(now=0).devices}
    assert all(before_up.values())

    runner = ScenarioRunner(simulator, catalog)
    runner.start("collector_down")
    assert simulator.state.collector_stalled is True

    # Collector staleness is a visibility problem, not a power event: every
    # device's own simulated truth is completely untouched.
    after_up = {item.device_id: item.up for item in simulator.snapshot(now=0).devices}
    assert after_up == before_up


async def test_collector_gap_is_visible_as_no_poll_not_as_device_down(topology):
    simulator = FieldSimulator(topology, seed=108)
    source = SimulatorSource(simulator)
    assert await source.poll() is not None

    simulator.collector_stall(True)
    assert await source.poll() is None
    # Ground truth is still fine underneath the stalled collector.
    assert simulator.device_up("CAM-01")
