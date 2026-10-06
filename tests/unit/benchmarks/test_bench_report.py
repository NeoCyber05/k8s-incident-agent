import json

from aiops_its.benchmarks.its.metrics import aggregate
from aiops_its.benchmarks.its.models import (
    AIOPS,
    BASELINE,
    RULE_BASED,
    BenchmarkCase,
    ExpectedRoot,
    FiredAlert,
    RunResult,
    SystemVerdict,
)
from aiops_its.benchmarks.its.report import write_report
from aiops_its.its.simulator.scenarios import ScenarioStep


def make_run(case_id, category, top, repeat=0, status="valid"):
    case = BenchmarkCase(
        case_id=case_id,
        title=case_id,
        source="named",
        category=category,
        difficulty="medium",
        steps=(ScenarioStep(at=0, action="grid_off", target="CB-01"),),
        roots=(ExpectedRoot("CB-01", frozenset({"ITSCabinetPowerFailure"}), "nga-tu-so"),),
        expect_alerts=frozenset({"ITSCabinetPowerFailure"}),
    )
    alert = FiredAlert("a1", "ITSCabinetPowerFailure", {"site": "nga-tu-so"}, "CB-01", "nga-tu-so", 300, 315)
    verdicts = {
        BASELINE: SystemVerdict(BASELINE, 4, ("SW-01", "CB-01"), 4, 0, {"nga-tu-so": ("SW-01", "CB-01")}, 315),
        RULE_BASED: SystemVerdict(RULE_BASED, 1, ("CB-01",), 1, 3, {"nga-tu-so": ("CB-01",)}, 315),
        AIOPS: SystemVerdict(AIOPS, 1, (top,), 1, 3, {"nga-tu-so": (top,)}, 315),
    }
    return RunResult(case, "offline", repeat, status=status, reason=None if status == "valid" else "timeout",
                     fault_at=300, alerts=[alert], verdicts=verdicts)


def test_write_report(tmp_path):
    runs = [make_run("power_fail", "power", "CB-01"), make_run("out_of_order", "timing", "CB-01"),
            make_run("uplink_cut", "network", "CB-01", status="invalid")]
    systems = [BASELINE, RULE_BASED, AIOPS]
    aggregates = aggregate(runs, systems, {})
    metadata = {"mode": "offline", "suite": "smoke", "seed": 2026, "repeats": 1, "git_sha": "abc123",
                "model": None, "unsupported_rules": [], "dropped_cases": [], "pricing": {}}

    out = write_report(tmp_path / "its-test", runs, aggregates, metadata, systems)

    for name in ("results.json", "summary.md", "radar.png", "bars.png", "heatmap.png"):
        assert (out / name).is_file() and (out / name).stat().st_size > 0, name
    data = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert data["metadata"]["git_sha"] == "abc123" and len(data["runs"]) == 3
    assert data["runs"][0]["case"]["roots"][0]["alerts"] == ["ITSCabinetPowerFailure"]
    summary = (out / "summary.md").read_text(encoding="utf-8")
    for text in (BASELINE, RULE_BASED, AIOPS, "Theo nhóm lỗi", "Theo độ khó", "power", "timing",
                 "Ca không hợp lệ", "uplink_cut", "Giảm nhiễu"):
        assert text in summary, text


def test_report_handles_no_valid_runs(tmp_path):
    runs = [make_run("power_fail", "power", "CB-01", status="invalid")]
    systems = [BASELINE, RULE_BASED, AIOPS]
    out = write_report(tmp_path / "empty", runs, aggregate(runs, systems, {}), {"mode": "offline"}, systems)
    assert "n/a" in (out / "summary.md").read_text(encoding="utf-8")
    assert (out / "radar.png").is_file()
