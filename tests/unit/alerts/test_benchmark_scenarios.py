import pytest
from aiops_its.bff.api import AIOPSLAB_SCENARIOS, list_benchmark_scenarios


@pytest.mark.asyncio
async def test_list_benchmark_scenarios():
    res = await list_benchmark_scenarios()
    assert "items" in res
    assert res["total"] == len(AIOPSLAB_SCENARIOS)
    assert res["total"] >= 5

    # Check key AIOpsLab benchmark scenarios exist
    ids = [s["id"] for s in res["items"]]
    assert "misconfig_app_hotel_res" in ids
    assert "k8s_target_port_misconfig" in ids
    assert "revoke_auth_mongodb" in ids
    assert "astronomy_shop_high_cpu" in ids
    assert "pod_failure_hotel_res" in ids


def test_benchmark_scenarios_have_required_metadata():
    for scenario in AIOPSLAB_SCENARIOS:
        assert "id" in scenario
        assert "name" in scenario
        assert "app" in scenario
        assert "problem_id" in scenario
        assert "service" in scenario
        assert "fault_type" in scenario
        assert "phase" in scenario
        assert "severity" in scenario
        assert "description" in scenario
        assert "expected_root_cause" in scenario
        assert scenario["severity"] in ["critical", "warning", "info"]
