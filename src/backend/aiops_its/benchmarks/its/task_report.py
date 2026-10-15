"""Markdown/JSON report for the iot2 four-task benchmark."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from pathlib import Path
from typing import Any

from aiops_its.benchmarks.its.models import DIFFICULTIES


def _pct(value: Any) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _num(value: Any, digits: int = 1) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _ci(score: Mapping[str, Any] | None, fmt=_pct) -> str:
    if not score:
        return "n/a"
    value = "n/a" if score.get("value") is None else fmt(score["value"])
    text = f"{value} (n={score['n']})"
    lo, hi = (score.get("ci95") or [None, None])
    return text if lo is None or hi is None else f"{text} [{fmt(lo)}–{fmt(hi)}]"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *("| " + " | ".join(row) + " |" for row in rows), ""]


def _rows(summary: Mapping[str, Any], spec: Sequence[tuple[str, Any]]) -> list[list[str]]:
    return [[label, *(render(summary[s]["overall"]) for s in summary)] for label, render in spec]


def render_markdown(summary: Mapping[str, Any], meta: Mapping[str, Any]) -> str:
    systems = list(summary)
    header = ["Chỉ số", *systems]
    lines = ["# IoT AIOps Benchmark v2 (Detection → Localization → Analysis → Mitigation)", ""]
    lines += [f"- {key}: `{value}`" for key, value in meta.items()] + [""]
    sections = [
        ("1. Detection", [
            ("Precision", lambda o: _pct(o["detection"]["precision"])),
            ("Recall", lambda o: _pct(o["detection"]["recall"])),
            ("F1 [CI95]", lambda o: f"{_pct(o['detection']['f1'])} [{_pct(o['detection']['f1_ci95'][0])}–{_pct(o['detection']['f1_ci95'][1])}]"),
            ("FPR (đối chứng)", lambda o: _pct(o["detection"]["fpr"])),
            ("TTD p50 (s)", lambda o: _num(o["detection"]["ttd"]["p50"])),
        ]),
        ("2. Localization", [
            ("Top-1 [CI95]", lambda o: _ci(o["localization"]["top1"])),
            ("Top-3", lambda o: _ci(o["localization"]["top3"])),
            ("Top-5", lambda o: _ci(o["localization"]["top5"])),
            ("MRR [CI95]", lambda o: _ci(o["localization"]["mrr"], lambda v: f"{v:.3f}")),
            ("Symptom masking", lambda o: _ci(o["localization"]["symptom_masking_rate"])),
            ("TTL p50 (s)", lambda o: _num(o["localization"]["ttl"]["p50"])),
        ]),
        ("3. Analysis", [
            ("Layer accuracy [CI95]", lambda o: _ci(o["analysis"]["layer_accuracy"])),
            ("Fault-type accuracy [CI95]", lambda o: _ci(o["analysis"]["fault_accuracy"])),
            ("Reasoning (Judge 1–10)", lambda o: _ci(o["analysis"]["reasoning_score"], lambda v: f"{v:.2f}")),
            ("TTA p50 (s)", lambda o: _num(o["analysis"]["tta"]["p50"])),
        ]),
        ("4. Mitigation", [
            ("Success [CI95]", lambda o: _ci(o["mitigation"]["success_rate"])),
            ("Verified healthy", lambda o: _ci(o["mitigation"]["verified_healthy_rate"])),
            ("Side-effect rate", lambda o: _ci(o["mitigation"]["side_effect_rate"])),
            ("TTM p50 (s)", lambda o: _num(o["mitigation"]["ttm"]["p50"])),
        ]),
        ("5. Vận hành", [
            ("Turns", lambda o: _num(o["operations"]["turn_count"])),
            ("Tool calls", lambda o: _num(o["operations"]["tool_calls_count"])),
            ("Valid action ratio", lambda o: _pct(o["operations"]["valid_action_ratio"])),
            ("Tokens in / out", lambda o: f"{_num(o['operations']['tokens_in'], 0)} / {_num(o['operations']['tokens_out'], 0)}"),
            ("Cost USD / case", lambda o: _num(o["operations"]["est_cost_usd"], 4)),
        ]),
    ]
    for title, spec in sections:
        lines += [f"## {title}", "", *_table(header, _rows(summary, spec))]
    lines += ["## 6. Top-1 theo độ khó", "", *_table(["Độ khó", *systems], [
        [d, *(_ci(summary[s]["by_difficulty"].get(d, {}).get("localization", {}).get("top1")) for s in systems)]
        for d in DIFFICULTIES])]
    families = sorted({f for s in systems for f in summary[s]["by_family"]})
    lines += ["## 7. Top-1 theo family", "", *_table(["Family", *systems], [
        [f, *(_ci(summary[s]["by_family"].get(f, {}).get("localization", {}).get("top1")) for s in systems)]
        for f in families])]
    lines += ["## 8. Chênh lệch theo cặp so với baseline (cùng ca)", ""]
    paired = [s for s in systems if "vs_baseline" in summary[s]]
    if paired:
        lines += _table(
            ["Hệ thống", "ΔTop-1 [CI95]", "ΔMitigation success [CI95]"],
            [[s, *(f"{_num(d['delta'], 3)} [{_num(d['ci95'][0], 3)}, {_num(d['ci95'][1], 3)}] (n={d['n']})"
                   for d in (summary[s]["vs_baseline"]["top1"], summary[s]["vs_baseline"]["mitigation_success"]))]
             for s in paired])
    else:
        lines += ["n/a — không có cặp baseline cùng ca.", ""]
    return "\n".join(lines)


def write_outputs(out_dir: Path, records: Sequence[Mapping[str, Any]], summary: Mapping[str, Any],
                  meta: Mapping[str, Any], *, write_records: bool = True) -> None:
    """Write report artifacts; a CLI may already have flushed the canonical JSONL."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if write_records:
        with (out_dir / "results.jsonl").open("w", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    (out_dir / "summary.json").write_text(json.dumps({"meta": meta, "summary": summary}, ensure_ascii=False,
                                                     indent=2, default=str), encoding="utf-8")
    (out_dir / "summary.md").write_text(render_markdown(summary, meta), encoding="utf-8")
