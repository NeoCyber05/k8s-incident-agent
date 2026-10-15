from collections import Counter

import pytest

from aiops_its.benchmarks.its.iot import intervention_fingerprint
from aiops_its.benchmarks.its.catalog import BenchmarkConfigError
from aiops_its.benchmarks.its.iot2 import (
    QUOTA, affected_devices, generate_iot2_cases, iot2_topology, stratified_sample,
)
from aiops_its.benchmarks.its.taxonomy import FAULT_TYPES, LAYERS, MITIGATION_ACTIONS, WORK_ORDER


@pytest.fixture(scope="module")
def topology():
    return iot2_topology()


@pytest.fixture(scope="module")
def cases(topology):
    return generate_iot2_cases(topology, seed=2026)


def test_topology_has_failover_capable_and_single_uplink_sites(topology):
    per_site = Counter(u.site_id for u in topology.nodes("uplink"))
    assert len(topology.nodes("site")) == 40
    assert sum(c > 1 for c in per_site.values()) >= 15
    assert sum(c == 1 for c in per_site.values()) >= 15


def test_quota_matches_spec_stratification(cases):
    assert Counter(c.difficulty for c in cases) == QUOTA == {"easy": 75, "medium": 105, "hard": 120}
    assert len({intervention_fingerprint(c) for c in cases}) == 300
    assert len({c.case_id for c in cases}) == 300


def test_easy_tier_is_negative_controls_only(cases):
    easy = [c for c in cases if c.difficulty == "easy"]
    assert all(c.negative_control and not c.roots and c.mitigation is None for c in easy)
    assert not any(c.negative_control for c in cases if c.difficulty != "easy")


def test_positive_cases_carry_full_ground_truth(cases):
    for case in (c for c in cases if not c.negative_control):
        assert case.roots and case.mitigation is not None, case.case_id
        assert all(r.layer in LAYERS and r.fault_type in FAULT_TYPES for r in case.roots), case.case_id
        assert case.mitigation.action in MITIGATION_ACTIONS, case.case_id


def test_hard_tier_is_structurally_hard(cases, topology):
    hard = [c for c in cases if c.difficulty == "hard"]
    for case in hard:
        assert len(affected_devices(case, topology)) >= 4 or len(case.roots) >= 2, case.case_id
    late_or_silent = [c for c in hard if c.telemetry_gaps or any(not r.alerts for r in c.roots)]
    assert len(late_or_silent) / len(hard) >= 0.5


def test_uplink_family_mixes_failover_and_work_order(cases):
    actions = Counter(c.mitigation.action for c in cases if c.family == "uplink_storm")
    assert actions == {"switch_uplink_failover": 15, WORK_ORDER: 15}


def test_covers_many_device_types(cases, topology):
    types = {topology.node(s.target).device_type for c in cases for s in c.steps
             if s.target and topology.node(s.target).kind == "device"}
    assert len(types) >= 8


def test_generation_and_sampling_are_reproducible(topology, cases):
    assert generate_iot2_cases(topology, seed=2026) == cases
    sample = stratified_sample(cases, 2, seed=1)
    assert sample == stratified_sample(cases, 2, seed=1)
    assert Counter(c.family for c in sample) == {f: 2 for f in {c.family for c in cases}}


def test_exact_family_counts_and_independent_roots(cases, topology):
    assert Counter(c.family for c in cases) == {
        "normal_daynight": 25, "near_threshold_blip": 25, "short_link_blip": 25,
        "sensor_slow_drift": 20, "stuck_with_moving_neighbours": 20,
        "rtsp_hang_ping_ok": 20, "hardware_dead": 15, "device_port_flapping": 15,
        "environment_hazard": 15, "cabinet_power_cascade": 30, "uplink_storm": 30,
        "switch_down_cascade": 15, "poe_brownout_plus_drift": 30,
        "switch_plus_independent_sensor": 15,
    }
    for case in cases:
        if case.family == "poe_brownout_plus_drift":
            assert case.roots[0].site != case.roots[1].site
            assert not case.roots[0].alerts
        elif case.family == "switch_plus_independent_sensor":
            switch, sensor = case.roots
            assert switch.site == sensor.site
            assert not topology.is_ancestor(switch.node, sensor.node)


@pytest.mark.parametrize("kwargs", [{"n_sites": 0}, {"n_sites": -1}, {"n_sites": 1.5},
                                    {"backup_every": 0}, {"backup_every": -1}])
def test_topology_rejects_invalid_arguments(kwargs):
    with pytest.raises(BenchmarkConfigError):
        iot2_topology(**kwargs)


def test_insufficient_topology_has_actionable_error():
    with pytest.raises(BenchmarkConfigError, match="iot2 needs"):
        generate_iot2_cases(iot2_topology(n_sites=2), seed=2026)


def test_stratified_sample_rejects_negative_count(cases):
    with pytest.raises(BenchmarkConfigError):
        stratified_sample(cases, -1, seed=1)
    assert stratified_sample(cases, 0, seed=1) == []
    assert len(stratified_sample(cases, 100, seed=1)) == 300


def test_different_seed_changes_interventions(topology, cases):
    assert [intervention_fingerprint(c) for c in generate_iot2_cases(topology, seed=7)] != [
        intervention_fingerprint(c) for c in cases
    ]
