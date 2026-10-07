"""Report assembly for the ITS smart-alerting replay/live benchmark (Task 12).

The report is explicit, deliberately unglamorous JSON: config/model/source/
seed/train-validation-test window boundaries, per-case results for every
seed and detector, and a top-level ``evidence_level`` field that must never
be omitted or softened. No "X% improvement" framing is computed or printed
anywhere in this module -- only the measured numbers, per seed and per case.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
import json
from pathlib import Path
from typing import Any

from aiops_its.benchmarks.its.smart_alerting.metrics import summarize
from aiops_its.benchmarks.its.smart_alerting.replay import ReplayCase, ReplayResult

__all__ = ["build_report", "write_report"]


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {key: _plain(val) for key, val in asdict(value).items()}
    if isinstance(value, Mapping):
        return {str(key): _plain(val) for key, val in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(item) for item in value]
    return value


def build_report(
    results: Sequence[ReplayResult],
    cases: Sequence[ReplayCase],
    *,
    mode: str,
    seeds: Sequence[int],
    config_path: str | None,
    tolerance_seconds: float = 300.0,
) -> dict[str, Any]:
    """Assemble the full report dict. Pure function: no file I/O here (see ``write_report``)."""

    windows = {
        case.case_id: {"train_end": case.train_end, "validation_end": case.validation_end, "description": case.description}
        for case in cases
    }
    per_result = [
        {
            "case_id": r.case_id,
            "kind": r.kind,
            "detector": r.detector,
            "seed": r.seed,
            "synthetic": r.synthetic,
            "provenance": r.provenance,
            "ticks_evaluated": r.ticks_evaluated,
            "duration_seconds": r.duration_seconds,
            "fault_windows": _plain(r.fault_windows),
            "firing_events": _plain(r.firing_events),
            "cleared_events": _plain(r.cleared_events),
            "data_status_counts": r.data_status_counts,
            "forecast_predictions": _plain(r.forecast_predictions),
            "calibration": r.calibration,
        }
        for r in results
    ]
    return {
        "metadata": {
            "mode": mode,
            "seeds": list(seeds),
            "config_path": config_path,
            "tolerance_seconds": tolerance_seconds,
            "train_validation_test_windows": windows,
            "evidence_level": (
                "algorithm replay evidence (synthetic in-process data; NOT a production-gain claim; "
                "see src/backend/aiops_its/benchmarks/its/smart_alerting/__init__.py for the full "
                "evidence-level framing)"
                if mode == "replay"
                else "pipeline evidence (simulated live stack fault injection; still not real device history)"
            ),
            "no_improvement_framing": "this report intentionally prints no 'X% improvement' number; "
            "only measured per-seed, per-case figures for each detector",
        },
        "summary": summarize(results, tolerance_seconds),
        "results": per_result,
    }


def write_report(report: dict[str, Any], output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return output_path
