"""Benchmark output: results.json, a Vietnamese summary.md ready to paste, and charts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
import json
import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from aiops_its.benchmarks.its.metrics import localization_case, localization_verdict, topk  # noqa: E402
from aiops_its.benchmarks.its.models import AIOPS, AIOPS_LLM, BASELINE, CATEGORIES, RULE_BASED, RunResult  # noqa: E402

SYSTEM_COLORS = {BASELINE: "#2a78d6", RULE_BASED: "#eb6834", AIOPS: "#1baf7a", AIOPS_LLM: "#eda100"}
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_MUTED = "#52514e"
GRID = "#e4e3df"


# -- json --------------------------------------------------------------------


def to_plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: to_plain(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): to_plain(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(to_plain(item) for item in value)
    if isinstance(value, (list, tuple)):
        return [to_plain(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# -- formatting --------------------------------------------------------------


def _pct(score: Mapping[str, Any] | None) -> str:
    if not score or score.get("value") is None:
        return "n/a"
    text = f"{score['value'] * 100:.1f}%"
    if score.get("std") is not None:
        text += f" ±{score['std'] * 100:.1f}"
    return f"{text} (n={score['n']})"


def _num(value: Any, digits: int = 1) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def _overall_rows(overall: Mapping[str, Any], systems: Sequence[str]) -> list[list[str]]:
    def row(label: str, render) -> list[str]:
        return [label, *(render(overall[system]) for system in systems)]

    return [
        row("Số ca / số lần chạy hợp lệ", lambda s: f"{s['cases']} / {s['runs']}"),
        row("Tổng số thông báo", lambda s: str(s["notifications"])),
        row("Giảm nhiễu cảnh báo", lambda s: _pct(s["noise_reduction"])),
        row("Top-1 định vị node (offline: quyết định đầu)", lambda s: _pct(s["top1"])),
        row("Top-3 định vị node (offline: quyết định đầu)", lambda s: _pct(s["top3"])),
        row("Top-1 định vị node sau hội tụ", lambda s: _pct(s["converged_top1"])),
        row("Top-3 định vị node sau hội tụ", lambda s: _pct(s["converged_top3"])),
        row("Root recall (gốc được báo)", lambda s: _pct(s["root_recall"])),
        row("Đúng số incident/triệu chứng", lambda s: _pct(s["incident_accuracy"])),
        row("Tỷ lệ chọn sai gốc (thấp tốt)", lambda s: _pct(s["false_root_rate"])),
        row("MTTD trung bình (s)", lambda s: _num(s["mttd"]["mean"])),
        row("MTTD p95 (s)", lambda s: _num(s["mttd"]["p95"])),
        row("Phát hiện đúng lỗi: precision", lambda s: _num(s["detection"]["precision"], 3)),
        row("Phát hiện đúng lỗi: recall", lambda s: _num(s["detection"]["recall"], 3)),
        row("Phát hiện đúng lỗi: F1", lambda s: _num(s["detection"]["f1"], 3)),
        row("Có sự kiện: F1 (không chấm đúng lỗi)", lambda s: _num(s["event_detection"]["f1"], 3)),
        row("False positive rate (ca đối chứng)", lambda s: _num(s["detection"]["false_positive_rate"])),
    ]


def _group_rows(groups: Mapping[str, Any], systems: Sequence[str]) -> list[list[str]]:
    rows = []
    for name, per_system in groups.items():
        first = per_system[systems[0]]
        rows.append(
            [
                name,
                str(first["cases"]),
                *(_pct(per_system[system]["top1"]) for system in systems),
                *(str(per_system[system]["notifications"]) for system in systems),
            ]
        )
    return rows


def _case_rows(runs: Sequence[RunResult], systems: Sequence[str]) -> list[list[str]]:
    rows = []
    for run in runs:
        if run.status != "valid":
            continue
        aiops = run.verdicts.get(AIOPS)
        top1 = topk(localization_verdict(run, AIOPS), localization_case(run, AIOPS), 1) if aiops is not None else None
        mttd = None if aiops is None or aiops.detected_at is None else aiops.detected_at - run.fault_at
        rows.append(
            [
                run.case.case_id,
                run.case.category,
                run.case.difficulty,
                str(run.repeat),
                "/".join(str(run.verdicts[s].notifications) if s in run.verdicts else "-" for s in systems),
                "n/a" if top1 is None else f"{top1 * 100:.0f}%",
                _num(mttd),
            ]
        )
    return rows


def render_summary(
    runs: Sequence[RunResult], aggregates: Mapping[str, Any], metadata: Mapping[str, Any], systems: Sequence[str]
) -> str:
    ops = aggregates["operations"]
    lines = [
        "# Kết quả ITS Scientific Benchmark Suite",
        "",
        f"- Chế độ: `{metadata.get('mode')}` · Bộ ca: `{metadata.get('suite')}` · Lặp: {metadata.get('repeats')}"
        f" · Seed: {metadata.get('seed')}",
        f"- Fleet: `{metadata.get('fleet', {}).get('profile', 'unknown')}` · Thiết bị: {metadata.get('fleet', {}).get('devices', 'unknown')}"
        f" · Camera: {metadata.get('fleet', {}).get('cameras', 'unknown')} · Thiết bị khác: {metadata.get('fleet', {}).get('other_devices', 'unknown')}",
        f"- Mô hình LLM: `{metadata.get('model') or 'không dùng'}` · Commit: `{metadata.get('git_sha')}`"
        f" · Thời điểm (UTC): {metadata.get('generated_at')}",
        f"- Luật chưa mô phỏng offline: {', '.join(metadata.get('unsupported_rules') or []) or 'không có'}"
        f" · Ca sinh bị loại: {len(metadata.get('dropped_cases') or [])}",
        f"- Phiên bản chấm: {metadata.get('scoring_version', 'unspecified')} · Localization chỉ chấm node; chưa chấm loại lỗi hoặc lập luận RCA.",
        f"- LLM evidence: `{metadata.get('llm_evidence_mode') or 'không dùng'}`; ranking chỉ lấy ID trong tiêu đề root_causes, không lấy node trong giải thích/causal chain.",
        "",
        "## 1. So sánh tổng thể",
        "",
        *_table(["Chỉ số", *systems], _overall_rows(aggregates["overall"], systems)),
        "",
        "## 2. Khắc phục, kiểm chứng và chi phí LLM (aiops_its)",
        "",
        *_table(
            ["Chỉ số", "Giá trị"],
            [
                ["MTTR trung bình / p50 / p95 (s)", " / ".join(_num(ops["mttr"][k]) for k in ("mean", "p50", "p95"))],
                ["Tỷ lệ phục hồi thành công", _pct(ops["recovery_rate"])],
                ["Độ chính xác kiểm chứng (không báo nhầm 'đã sửa')", _pct(ops["verification_accuracy"])],
                ["Đề xuất đúng hành động", _pct(ops["proposal_accuracy"])],
                ["Số lần RCA có LLM", str(ops["rca_runs"])],
                ["Token vào / ra trung bình mỗi RCA", f"{_num(ops['tokens_in'], 0)} / {_num(ops['tokens_out'], 0)}"],
                ["Chi phí trung bình mỗi RCA (USD)", _num(ops["usd_per_rca"], 5)],
                ["Độ trễ RCA trung bình / p95 (s)", f"{_num(ops['latency']['mean'])} / {_num(ops['latency']['p95'])}"],
            ],
        ),
        "",
        "## 3. Theo nhóm lỗi (Top-1 và số thông báo)",
        "",
        *_table(
            ["Nhóm", "Số ca", *(f"Top-1 {s}" for s in systems), *(f"Thông báo {s}" for s in systems)],
            _group_rows(aggregates["by_category"], systems),
        ),
        "",
        "## 4. Theo độ khó",
        "",
        *_table(
            ["Độ khó", "Số ca", *(f"Top-1 {s}" for s in systems), *(f"Thông báo {s}" for s in systems)],
            _group_rows(aggregates["by_difficulty"], systems),
        ),
        "",
        "## 5. Chi tiết từng ca",
        "",
        *_table(
            ["Ca", "Nhóm", "Độ khó", "Lần", f"Thông báo ({'/'.join(systems)})", "Top-1 aiops_its", "MTTD aiops_its (s)"],
            _case_rows(runs, systems),
        ),
        "",
        "## 6. Mô phỏng (twin) và thiết bị thật",
        "",
    ]
    coverage = metadata.get("coverage") or {}
    if coverage:
        lines[2:2] = [
            f"- Bằng chứng: **{metadata.get('evidence_level', 'unspecified')}**; ca khác biệt: {coverage.get('unique_interventions')}; số lượt chạy: {len(runs)}.",
            f"- Seed offsets: {metadata.get('seed_offsets', [])}; phân bố độ khó: {coverage.get('difficulty', {})}.",
            "- Độ phủ loại thiết bị (mỗi ca có thể chứa nhiều loại):",
            *_table(["Loại thiết bị", "Số ca"], [[k, str(v)] for k, v in sorted(coverage.get('device_types', {}).items())]),
            "",
            "- Lượt chạy theo loại quan sát (môi trường / lỗi / thiếu dữ liệu / bình thường):",
            *_table(["Quan sát", "Hệ thống", "Lượt", "F1"], [
                [kind, system, str(summary["runs"]), _num(summary["detection"]["f1"])]
                for kind, per_system in aggregates.get("by_observation_kind", {}).items()
                for system, summary in per_system.items()
            ]),
            "",
        ]
    pairs = aggregates.get("hardware_pairs") or []
    if pairs:
        lines += _table(
            ["Ca", "Top-1 thật", "Top-1 twin", "MTTD thật (s)", "MTTD twin (s)", "MTTR thật (s)", "MTTR twin (s)"],
            [
                [
                    pair["case"],
                    _num(None if pair["real"]["top1"] is None else pair["real"]["top1"] * 100, 0) + "%",
                    _num(None if pair["twin"]["top1"] is None else pair["twin"]["top1"] * 100, 0) + "%",
                    _num(pair["real"]["mttd"]),
                    _num(pair["twin"]["mttd"]),
                    _num(pair["real"]["mttr"]),
                    _num(pair["twin"]["mttr"]),
                ]
                for pair in pairs
            ],
        )
        lines.append("")
        lines.append("MTTD trên thiết bị thật tính từ lúc người vận hành nhấn Enter (operator-marked).")
    else:
        lines.append("Không có cặp thiết bị thật / twin trong lần chạy này.")
    lines += ["", "## 7. Ca không hợp lệ / bỏ qua", ""]
    excluded = [*aggregates["invalid"], *aggregates["skipped"]]
    if excluded:
        lines += _table(
            ["Ca", "Chế độ", "Lần", "Trạng thái", "Lý do"],
            [[i["case_id"], i["mode"], str(i["repeat"]), i["status"], str(i["reason"] or "")] for i in excluded],
        )
    else:
        lines.append("Không có.")
    lines += [
        "",
        "## Định nghĩa",
        "",
        "- **baseline_alertmanager**: mỗi cảnh báo là một thông báo, không tương quan, xếp hạng theo thời điểm báo.",
        "- **rule_correlation**: inhibit_rules tĩnh theo nhãn (`cabinet_id`, `site`) + bảng ưu tiên cố định, không có đồ thị.",
        "- **aiops_its**: TopologyInhibitionPolicy + truy vết thượng nguồn theo topology (xác định, không LLM).",
        "- **aiops_its_llm**: như aiops_its nhưng xếp hạng gốc theo câu trả lời của agent LLM.",
        "- Top-k: nút gốc kỳ vọng nằm trong k ứng viên đầu của site đó (ca nhiều gốc chấm từng gốc).",
        "- Giảm nhiễu: 1 − tổng thông báo của hệ thống / tổng thông báo baseline.",
        "- Tỷ lệ chọn sai gốc: trên ca nhóm `negative` và ca một thiết bị; ứng viên số 1 của một site không phải gốc kỳ vọng,"
        " hoặc mở incident khi không được phép.",
        "- MTTD: từ lúc tiêm lỗi tới thông báo đầu tiên. MTTR: từ lúc duyệt hành động tới khi kiểm chứng thành công.",
        "- Lần chạy `invalid` (lỗi hạ tầng) được liệt kê nhưng không tính vào mẫu số.",
        "- Phát hiện đúng lỗi: mỗi root kỳ vọng phải có alert đúng node/site, lớp alert và metric/meaning nếu khai báo, sau lúc lỗi bắt đầu. Root bị bỏ sót là FN; thông báo không khớp là FP.",
        "- FP của ca có lỗi được khử trùng theo node/metric; ca đối chứng đóng góp một FP hoặc TN. False positive rate chỉ tính trên ca đối chứng.",
        "- Có sự kiện là chỉ số riêng ở mức ca: có bất kỳ thông báo nào. Không dùng điểm này để khẳng định phát hiện đúng lỗi.",
        "- Offline chấm localization tại thông báo đầu của site + 30 giây cho mọi suite; điểm sau hội tụ báo riêng. Không có quyết định vẫn tính là bỏ sót.",
        "- Với nhiều root cùng site, Top-1 là root recall trong một ứng viên, có trần 1 / số root; không so trực tiếp với accuracy một nhãn của AIOpsLab.",
        "- LLM sử dụng evidence/tool topology xác định; câu trả lời rỗng không được thay bằng ranking xác định. Đây là kết quả hệ thống có tool hỗ trợ.",
        "- Một khoảng thiếu dữ liệu ngắn không được biến thành giá trị 0; khoảng kéo dài có thể phải báo dữ liệu cũ.",
        "- Sự kiện môi trường vượt ngưỡng không có nghĩa cảm biến hỏng. Ngưỡng mô phỏng là cấu hình minh họa theo site.",
        "- Offline dùng simulator và rule mirror; không chứng minh phần cứng hay pipeline Alertmanager/RCA live.",
    ]
    return "\n".join(lines) + "\n"


# -- charts ------------------------------------------------------------------


def _style(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=INK_MUTED, labelsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _value(score: Mapping[str, Any] | None) -> float | None:
    return None if not score else score.get("value")


def _radar(path: Path, overall: Mapping[str, Any], systems: Sequence[str]) -> None:
    labels = ["Top-1", "Top-3", "Giảm nhiễu", "Đúng incident", "1 − sai gốc", "Tốc độ phát hiện"]
    mttds = {s: overall[s]["mttd"]["mean"] for s in systems}
    fastest = min((value for value in mttds.values() if value), default=None)
    angles = [n / len(labels) * 2 * math.pi for n in range(len(labels))]
    fig = plt.figure(figsize=(6.4, 6.4), facecolor=SURFACE)
    ax = fig.add_subplot(polar=True, facecolor=SURFACE)
    for system in systems:
        s = overall[system]
        false_root = _value(s["false_root_rate"])
        values = [
            _value(s["top1"]),
            _value(s["top3"]),
            max(0.0, _value(s["noise_reduction"]) or 0.0),
            _value(s["incident_accuracy"]),
            None if false_root is None else 1 - false_root,
            None if not fastest or not mttds[system] else fastest / mttds[system],
        ]
        points = [0.0 if value is None else value for value in values]
        ax.plot([*angles, angles[0]], [*points, points[0]], color=SYSTEM_COLORS[system], linewidth=2, label=system)
        ax.scatter(angles, points, color=SYSTEM_COLORS[system], s=36, edgecolors=SURFACE, linewidths=2, zorder=3)
    ax.set_xticks(angles, labels, color=INK, fontsize=9)
    ax.set_ylim(0, 1)
    ax.set_yticks([0.25, 0.5, 0.75, 1.0], ["25%", "50%", "75%", "100%"], color=INK_MUTED, fontsize=8)
    ax.grid(color=GRID)
    ax.set_title("Điểm chuẩn hóa theo hệ thống (1 = tốt nhất)", color=INK, fontsize=11, pad=18)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.06), ncol=2, frameon=False, fontsize=9)
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor=SURFACE)
    plt.close(fig)


def _label_bars(ax, bars, values: Sequence[float | None], fmt: str) -> None:
    for bar, value in zip(bars, values):
        text = "n/a" if value is None else fmt.format(value)
        ax.annotate(text, (bar.get_x() + bar.get_width() / 2, bar.get_height()), xytext=(0, 3),
                    textcoords="offset points", ha="center", va="bottom", fontsize=7, color=INK_MUTED)


def _bars(path: Path, aggregates: Mapping[str, Any], systems: Sequence[str]) -> None:
    categories = [c for c in CATEGORIES if c in aggregates["by_category"]] or ["(trống)"]
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 4.6), facecolor=SURFACE,
                                      gridspec_kw={"width_ratios": [3, 2]})
    width = 0.8 / max(1, len(systems))
    for index, system in enumerate(systems):
        values = [aggregates["by_category"].get(c, {}).get(system, {}).get("notifications", 0) for c in categories]
        xs = [n + index * width for n in range(len(categories))]
        bars = left.bar(xs, values, width=width - 0.02, color=SYSTEM_COLORS[system], label=system,
                        edgecolor=SURFACE, linewidth=2)
        _label_bars(left, bars, values, "{:.0f}")
    left.set_xticks([n + width * (len(systems) - 1) / 2 for n in range(len(categories))], categories)
    left.set_ylabel("Số thông báo", color=INK_MUTED)
    left.set_title("Thông báo theo nhóm lỗi", color=INK, fontsize=11)
    left.legend(frameon=False, fontsize=8)
    _style(left)

    names, values, colors, hatches = [], [], [], []
    for system in systems:
        names.append(f"MTTD\n{system}")
        values.append(aggregates["overall"][system]["mttd"]["mean"])
        colors.append(SYSTEM_COLORS[system])
        hatches.append("")
    names.append(f"MTTR\n{AIOPS}")
    values.append(aggregates["operations"]["mttr"]["mean"])
    colors.append(SYSTEM_COLORS[AIOPS])
    hatches.append("//")
    bars = right.bar(range(len(names)), [v or 0.0 for v in values], color=colors, edgecolor=SURFACE, linewidth=2)
    for bar, hatch in zip(bars, hatches):
        bar.set_hatch(hatch)
    _label_bars(right, bars, values, "{:.1f}s")
    right.set_xticks(range(len(names)), names, fontsize=7)
    right.set_ylabel("Giây", color=INK_MUTED)
    right.set_title("MTTD / MTTR trung bình", color=INK, fontsize=11)
    _style(right)
    fig.tight_layout()
    fig.savefig(path, dpi=150, facecolor=SURFACE)
    plt.close(fig)


def _heatmap(path: Path, aggregates: Mapping[str, Any], systems: Sequence[str]) -> None:
    categories = [c for c in CATEGORIES if c in aggregates["by_category"]] or ["(trống)"]
    matrix = [
        [_value(aggregates["by_category"].get(c, {}).get(system, {}).get("top1")) for c in categories]
        for system in systems
    ]
    fig, ax = plt.subplots(figsize=(1.3 * len(categories) + 2.5, 0.7 * len(systems) + 1.6), facecolor=SURFACE)
    cmap = plt.get_cmap("Blues").copy()
    cmap.set_bad("#d9d8d4")
    data = [[math.nan if value is None else value for value in row] for row in matrix]
    ax.imshow(data, cmap=cmap, vmin=0, vmax=1, aspect="auto")
    for i, row in enumerate(matrix):
        for j, value in enumerate(row):
            text = "n/a" if value is None else f"{value * 100:.0f}%"
            ink = "#ffffff" if value is not None and value > 0.6 else INK
            ax.text(j, i, text, ha="center", va="center", fontsize=8, color=ink)
    ax.set_xticks(range(len(categories)), categories, fontsize=9, color=INK)
    ax.set_yticks(range(len(systems)), systems, fontsize=9, color=INK)
    ax.set_title("Top-1 định vị node theo hệ thống × nhóm lỗi", color=INK, fontsize=11)
    for spine in ax.spines.values():
        spine.set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=150, facecolor=SURFACE)
    plt.close(fig)


# -- entry point -------------------------------------------------------------


def write_report(
    output_dir: str | Path,
    runs: Sequence[RunResult],
    aggregates: Mapping[str, Any],
    metadata: Mapping[str, Any],
    systems: Sequence[str],
) -> Path:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    document = {"metadata": to_plain(metadata), "aggregates": to_plain(aggregates), "runs": to_plain(list(runs))}
    (out / "results.json").write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "summary.md").write_text(render_summary(runs, aggregates, metadata, systems), encoding="utf-8")
    _radar(out / "radar.png", aggregates["overall"], systems)
    _bars(out / "bars.png", aggregates, systems)
    _heatmap(out / "heatmap.png", aggregates, systems)
    return out
