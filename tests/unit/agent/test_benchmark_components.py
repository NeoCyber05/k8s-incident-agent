from k8s_incident_agent.agent.benchmark.protocol import BenchmarkAction
from k8s_incident_agent.agent.benchmark.runner import (
    advertised_components_from_services,
    render_summary_markdown,
    stub_decision,
    summarize_payload,
    task_family_from_problem_id,
    write_summary,
)


def test_components_are_sorted_unique_and_exclude_blank():
    assert advertised_components_from_services(["frontend", "geo", "geo", ""]) == (
        "frontend",
        "geo",
    )


def test_task_family_from_problem_id():
    assert task_family_from_problem_id("misconfig_app_hotel_res-detection-1") == "detection"
    assert task_family_from_problem_id("noop_detection_hotel_reservation-1") == "detection"
    assert task_family_from_problem_id("misconfig_app_hotel_res-localization-1") == "localization"
    assert task_family_from_problem_id("misconfig_app_hotel_res-analysis-1") == "analysis"


def test_task_family_rejects_unknown_problem_id():
    import pytest

    with pytest.raises(ValueError, match="task family"):
        task_family_from_problem_id("not-a-real-problem")


def test_stub_decision_observes_then_submits_yes_for_detection():
    first = stub_decision(
        "Please take the next action",
        {
            "task_family": "detection",
            "step": 0,
            "namespace": "test-hotel-reservation",
            "available_actions": {"get_logs": {}, "submit": {}},
        },
    )
    assert isinstance(first, BenchmarkAction)
    assert first.name == "get_logs"
    assert first.args == ("test-hotel-reservation", "geo")
    second = stub_decision(
        "logs",
        {"task_family": "detection", "step": 1, "available_actions": {"submit": {}}},
    )
    assert "submit('Yes')" in second


def test_summary_markdown_includes_official_metrics(tmp_path):
    payload = {
        "problem_id": "misconfig_app_hotel_res-detection-1",
        "session_id": "abc",
        "results": {
            "Detection Accuracy": "Correct",
            "TTD": 12.5,
            "steps": 2,
            "in_tokens": 10,
            "out_tokens": 20,
        },
        "vietops": {"task_family": "detection", "model": "gemini/gemini-2.5-flash"},
    }
    row = summarize_payload(payload)
    assert row["score"] == "Correct"
    assert row["time_metric"] == "TTD"
    markdown = render_summary_markdown([row], model="gemini/gemini-2.5-flash")
    assert "misconfig_app_hotel_res-detection-1" in markdown
    assert "TTD=12.5" in markdown
    path = write_summary([row], tmp_path, model="gemini/gemini-2.5-flash")
    assert path.name == "latest-summary.md"
    assert (tmp_path / "latest-summary.json").is_file()
