from __future__ import annotations

import pytest

from k8s_incident_agent.rca.action_mapper import ActionMapper

CONTEXT = {
    "cluster": "primary",
    "namespace": "payments",
    "resource_kind": "Deployment",
    "resource_name": "checkout",
    "workload": "checkout",
}
VALID_ARGS = {}


@pytest.fixture
def mapper():
    return ActionMapper()


def test_mapper_only_marks_registered_typed_suggestion_executable(mapper):
    mapped = mapper.map(
        {
            "action": "Restart checkout deployment",
            "risk": "LOW",
            "tool": {"name": "restart_workload", "arguments": VALID_ARGS},
        },
        context=CONTEXT,
    )
    assert mapped["executable_action"]["name"] == "restart_workload"


def test_free_text_suggestion_has_no_execution_reference(mapper):
    mapped = mapper.map({"action": "Run any useful command", "risk": "LOW"}, context=CONTEXT)
    assert "executable_action" not in mapped
