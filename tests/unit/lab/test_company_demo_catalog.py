"""The eight demo-ready narratives for the company simulation demo (Task 6).

Two cloud scenarios (C01=astronomy_shop_high_cpu, C02=pod_failure_hotel_res,
picked from the checked-in ``aiopslab`` suite as the most demo-friendly of
its five scenarios) plus six IoT scenarios in the new ``iot-demo`` suite
(I01..I06): power_ups_cascade, uplink_isolation, camera_stream_hang,
water_level_rise, sensor_sample_stuck, collector_gap.

Covers the Task 6 checklist: every scenario carries a full
``ScenarioExplanation`` and a non-empty expected alert family, IoT targets
resolve against the real simulator topology (or are deliberately
out-of-resolution-scope, like the collector), the three original ``aiopslab``
fixture scenarios are untouched, and duplicate/unknown-capability
configuration still fails loudly.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.lab.catalog import LabCatalog, LabCatalogConfigurationError
from aiops_its.lab.domain import LabScenario
from aiops_its.lab.readiness import resolve_iot_target
from aiops_its.lab.runner import load_configured_lab_catalog
from aiops_its.rca.log_profiles import default_log_profiles_path

REPO_ROOT = Path(__file__).parents[3]
SUITES_DIR = REPO_ROOT / "config" / "lab" / "suites"
LOG_PROFILES_PATH = REPO_ROOT / "config" / "log_profiles.yaml"

CLOUD_DEMO_IDS = ("astronomy_shop_high_cpu", "pod_failure_hotel_res")
UNTOUCHED_FIXTURE_IDS = ("revoke_auth_mongodb", "astronomy_shop_high_cpu", "pod_failure_hotel_res")
IOT_DEMO_IDS = (
    "power_ups_cascade",
    "uplink_isolation",
    "camera_stream_hang",
    "water_level_rise",
    "sensor_sample_stuck",
    "collector_gap",
)

_VIETNAMESE_MARKERS = re.compile("[ăâêôơưđĂÂÊÔƠƯĐáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ]")


def _explanation_fields(scenario: LabScenario) -> tuple[str, ...]:
    assert scenario.explanation is not None, f"{scenario.scenario_id} is missing explanation"
    explanation = scenario.explanation
    return (
        explanation.context,
        explanation.normal_behavior,
        explanation.injected_change,
        *explanation.expected_sequence,
        *explanation.evidence_to_watch,
        *explanation.recovery_steps,
        *explanation.success_criteria,
    )


@pytest.fixture(scope="module")
def catalog():
    return load_configured_lab_catalog()


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path())


# ---------------------------------------------------------------------------
# The three original aiopslab fixture scenarios are untouched.
# ---------------------------------------------------------------------------


def test_aiopslab_suite_keeps_all_five_scenarios_including_three_untouched_fixtures(catalog):
    scenarios = catalog.list_scenarios("aiopslab")
    assert len(scenarios) == 5
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}
    assert {"misconfig_app_hotel_res", "k8s_target_port_misconfig", *UNTOUCHED_FIXTURE_IDS} == set(by_id)

    # revoke_auth_mongodb (not chosen as a demo narrative) keeps its original
    # fixture shape exactly: still fixture mode, still no explanation.
    untouched = by_id["revoke_auth_mongodb"]
    assert untouched.execution_mode == "fixture"
    assert untouched.explanation is None
    assert untouched.fixture_observations.metrics
    assert untouched.expected_root_cause == (
        "Database user lost required readWrite role on hotel-reservation database"
    )


@pytest.mark.parametrize("scenario_id", UNTOUCHED_FIXTURE_IDS)
def test_demo_cloud_scenarios_remain_fixture_mode_scenarios(catalog, scenario_id):
    scenario = catalog.get_scenario("aiopslab", scenario_id)
    assert scenario.execution_mode == "fixture"
    assert scenario.domain == "cloud"
    assert scenario.runtime_kind == "aiopslab"
    assert scenario.fixture_observations.metrics or scenario.fixture_observations.logs


# ---------------------------------------------------------------------------
# All eight demo-ready narratives: full explanation, non-empty alert family.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario_id", CLOUD_DEMO_IDS)
def test_cloud_demo_narratives_have_a_full_vietnamese_explanation(catalog, scenario_id):
    scenario = catalog.get_scenario("aiopslab", scenario_id)
    fields = _explanation_fields(scenario)
    assert all(isinstance(field, str) and field.strip() for field in fields)
    assert any(_VIETNAMESE_MARKERS.search(field) for field in fields)
    assert scenario.expected_alert_names


@pytest.mark.parametrize("scenario_id", IOT_DEMO_IDS)
def test_iot_demo_narratives_have_a_full_vietnamese_explanation(catalog, scenario_id):
    scenario = catalog.get_scenario("iot-demo", scenario_id)
    fields = _explanation_fields(scenario)
    assert all(isinstance(field, str) and field.strip() for field in fields)
    assert any(_VIETNAMESE_MARKERS.search(field) for field in fields)
    assert scenario.expected_alert_names
    assert scenario.domain == "iot"
    assert scenario.runtime_kind == "its_simulator"
    assert scenario.simulator_scenario is not None


def test_iot_demo_suite_has_exactly_the_six_planned_scenarios(catalog):
    scenario_ids = {scenario.scenario_id for scenario in catalog.list_scenarios("iot-demo")}
    assert scenario_ids == set(IOT_DEMO_IDS)


# ---------------------------------------------------------------------------
# IoT targets resolve against the real simulator topology (allowed
# source/target capability), except the collector-wide scenario, which is
# deliberately outside resolve_iot_target's node-resolution scope.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario_id",
    ["power_ups_cascade", "uplink_isolation", "camera_stream_hang"],
)
def test_iot_target_resolves_to_a_real_simulator_backed_node(catalog, topology, scenario_id):
    scenario = catalog.get_scenario("iot-demo", scenario_id)
    resolved = resolve_iot_target(scenario, topology)
    assert resolved == scenario.target_ref.node_id


def test_collector_gap_target_kind_is_not_node_resolvable_by_design(catalog, topology):
    scenario = catalog.get_scenario("iot-demo", "collector_gap")
    assert scenario.target_ref.kind == "collector"
    assert resolve_iot_target(scenario, topology) is None


@pytest.mark.parametrize("scenario_id", ["water_level_rise", "sensor_sample_stuck"])
def test_passive_sensor_targets_are_not_resolved_by_resolve_iot_target(catalog, topology, scenario_id):
    """``resolve_iot_target`` (``lab/readiness.py``, out of Task 6's scope) requires
    every device-kind target to have at least one allowed recovery action, so
    it never resolves to a purely observational sensor (water_level/
    temperature_humidity both ship with ``allowed_actions: []`` -- there is
    nothing for an operator to reboot/reset; recovery is "the environment
    changes back" or "clear the simulated fault profile", not a field
    action). This is documented current behaviour, not a bug Task 6 can fix
    without touching readiness.py: a later task's runner must resolve these
    two scenarios' nodes some other way (e.g. node_id-only, bypassing the
    action-capability filter) before they can actually run end to end."""

    scenario = catalog.get_scenario("iot-demo", scenario_id)
    node = topology.node(scenario.target_ref.node_id)
    assert node.type_spec.allowed_actions == ()
    assert resolve_iot_target(scenario, topology) is None


def test_camera_stream_hang_target_device_supports_the_recovery_action(catalog, topology):
    scenario = catalog.get_scenario("iot-demo", "camera_stream_hang")
    node = topology.node(scenario.target_ref.node_id)
    assert node.device_type == "camera"
    assert "reset_poe_port" in node.type_spec.allowed_actions


def test_water_level_rise_target_metric_exists_on_the_device_type(catalog, topology):
    scenario = catalog.get_scenario("iot-demo", "water_level_rise")
    node = topology.node(scenario.target_ref.node_id)
    assert node.type_spec.metric(scenario.target_ref.metric) is not None
    assert node.type_spec.metric(scenario.target_ref.metric).meaning == "environment"


def test_sensor_sample_stuck_target_metric_is_the_device_health_age_route(catalog, topology):
    scenario = catalog.get_scenario("iot-demo", "sensor_sample_stuck")
    node = topology.node(scenario.target_ref.node_id)
    metric = node.type_spec.metric(scenario.target_ref.metric)
    assert metric is not None
    assert metric.meaning == "device_health"
    assert metric.critical == pytest.approx(300.0)


# ---------------------------------------------------------------------------
# Configuration errors: duplication and unknown capability still fail loudly.
# ---------------------------------------------------------------------------


def _write_yaml(path: Path, document: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def _iot_scenario(scenario_id: str, **overrides: object) -> dict:
    data = {
        "scenario_id": scenario_id,
        "public_metadata": {
            "name": "Test IoT scenario",
            "application": "ITS Traffic Network",
            "problem_id": f"{scenario_id}-detection-1",
            "service": "CB-01",
            "environment": "development",
            "severity": "critical",
            "description": "Test description.",
            "fault_type": "power_ups_cascade",
            "phase": "Detection / RCA",
        },
        "execution_mode": "telemetry",
        "signal_family": "metrics_and_logs",
        "domain": "iot",
        "runtime_kind": "its_simulator",
        "target_ref": {"kind": "cabinet", "node_id": "CB-01"},
        "simulator_scenario": "power_fail",
        "expected_alert_names": ("its_cabinet_power_failure",),
        "expected_root_cause": "Grid power loss on CB-01.",
    }
    data.update(overrides)
    return data


def test_rejects_duplicate_scenario_ids_within_the_iot_suite(tmp_path: Path) -> None:
    document = {
        "suite_id": "iot-demo-dup",
        "name": "dup",
        "description": "duplication check",
        "scenarios": [_iot_scenario("power_ups_cascade"), _iot_scenario("power_ups_cascade")],
    }
    _write_yaml(tmp_path / "suites" / "dup.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="duplicate scenario_id"):
        LabCatalog.from_directory(tmp_path / "suites", LOG_PROFILES_PATH)


def test_rejects_an_iot_scenario_with_no_target_ref_at_all(tmp_path: Path) -> None:
    document = {
        "suite_id": "iot-demo-missing-target",
        "name": "missing target",
        "description": "missing target_ref check",
        "scenarios": [
            {**_iot_scenario("power_ups_cascade"), "target_ref": None},
        ],
    }
    _write_yaml(tmp_path / "suites" / "missing.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="target_ref"):
        LabCatalog.from_directory(tmp_path / "suites", LOG_PROFILES_PATH)


def test_target_ref_naming_an_unknown_metric_fails_closed_at_resolution(topology) -> None:
    """A scenario can be loaded (the catalog itself cannot know the simulator
    topology's metric catalog), but resolving it against the real simulator
    topology must fail closed -- never silently match some other node."""

    scenario = LabScenario.model_validate(
        _iot_scenario(
            "power_ups_cascade",
            target_ref={
                "kind": "device",
                "node_id": "WATER_LEVEL-01",
                "device_type": "water_level",
                "metric": "not_a_real_metric",
            },
        )
        | {"suite_id": "iot-demo-unknown-metric"}
    )
    assert resolve_iot_target(scenario, topology) is None


def test_target_ref_device_type_mismatch_fails_closed_at_resolution(topology) -> None:
    scenario = LabScenario.model_validate(
        _iot_scenario(
            "camera_stream_hang",
            target_ref={"kind": "device", "node_id": "CAM-05", "device_type": "water_level"},
        )
        | {"suite_id": "iot-demo-type-mismatch"}
    )
    assert resolve_iot_target(scenario, topology) is None
