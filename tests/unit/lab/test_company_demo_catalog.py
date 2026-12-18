"""The cloud demo narratives for K8s simulation (AIOpsLab)."""

from __future__ import annotations

import re

import pytest

from k8s_incident_agent.lab.domain import LabScenario
from k8s_incident_agent.lab.runner import load_configured_lab_catalog

CLOUD_DEMO_IDS = ("astronomy_shop_high_cpu", "pod_failure_hotel_res")
UNTOUCHED_FIXTURE_IDS = ("revoke_auth_mongodb", "astronomy_shop_high_cpu", "pod_failure_hotel_res")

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
