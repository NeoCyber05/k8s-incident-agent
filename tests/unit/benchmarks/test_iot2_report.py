import json

from aiops_its.benchmarks.its.task_eval import summarize
from aiops_its.benchmarks.its.task_report import render_markdown, write_outputs


def _record(system, top1, detected=True):
    return {"run_id": "r", "scenario_id": f"c{top1}", "system": system, "repeat": 0, "status": "valid",
            "difficulty": "hard", "family": "f", "observation_kind": "fault",
            "evaluation": {"detection": {"positive": True, "detected": detected, "is_correct": detected, "ttd_seconds": 10.0},
                           "localization": {"top1": top1, "top3": 1.0, "top5": 1.0, "mrr": 1.0 if top1 else 0.5,
                                            "symptom_masking_rate": None, "ttl_seconds": 40.0},
                           "analysis": {"layer_accuracy": 1.0, "fault_accuracy": 0.0, "reasoning_score": None, "tta_seconds": 40.0},
                           "mitigation": {"actions": [], "success": False, "verified_healthy": None, "side_effect": False, "ttm_seconds": None}},
            "operations": {"turn_count": 0, "tool_calls_count": 0}}


def test_markdown_has_one_section_per_task_and_difficulty_table():
    summary = summarize([_record("baseline_alertmanager", 0.0), _record("aiops_its", 1.0)], iters=100)
    text = render_markdown(summary, {"run_id": "r", "cases": 1})
    for heading in ("Detection", "Localization", "Analysis", "Mitigation", "Vận hành", "Top-1 theo độ khó", "Top-1 theo family"):
        assert heading in text
    assert "aiops_its" in text and "100.0%" in text


def test_write_outputs_creates_three_files(tmp_path):
    records = [_record("aiops_its", 1.0)]
    write_outputs(tmp_path, records, summarize(records, iters=50), {"run_id": "r"})
    assert json.loads((tmp_path / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])["system"] == "aiops_its"
    assert "aiops_its" in json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["summary"]
    assert (tmp_path / "summary.md").read_text(encoding="utf-8").startswith("# ")


def test_report_keeps_all_eight_sections_without_baseline_and_null_metrics():
    record = _record("aiops_its", 1.0)
    record["evaluation"]["analysis"]["reasoning_score"] = None
    text = render_markdown(summarize([record], iters=20), {})
    assert len([line for line in text.splitlines() if line.startswith("## ")]) == 8
    assert "n/a" in text
    assert "n=1" in text


def test_paired_delta_uses_same_case_only():
    baseline, proposed = _record("baseline_alertmanager", 0.0), _record("aiops_its", 1.0)
    proposed["scenario_id"] = baseline["scenario_id"]
    text = render_markdown(summarize([baseline, proposed], iters=20), {})
    assert "1.000 [1.000, 1.000] (n=1)" in text
