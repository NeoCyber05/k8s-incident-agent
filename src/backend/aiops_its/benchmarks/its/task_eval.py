"""Four-task AIOps scoring (spec §2) for one case, and summaries over §6 records. Pure, no I/O."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from aiops_its.benchmarks.its.metrics import describe
from aiops_its.benchmarks.its.models import (
    BASELINE, DIFFICULTIES, BenchmarkCase, ExpectedRoot, FiredAlert, Finding, MitigationOutcome, TaskPrediction,
)
from aiops_its.benchmarks.its.stats import bootstrap_ci, paired_delta
from aiops_its.benchmarks.its.taxonomy import WORK_ORDER
from aiops_its.its.topology import Topology

TOP_K = (1, 3, 5)
OPERATION_KEYS = ("turn_count", "tool_calls_count", "valid_action_ratio", "tokens_in", "tokens_out",
                  "est_cost_usd", "wall_seconds")


def _mean(values: Sequence[Any]) -> float | None:
    values = [float(v) for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _elapsed(at: float | None, since: float | None) -> float | None:
    return None if at is None or since is None else round(at - since, 3)


def fault_onset(case: BenchmarkCase, fault_at: float) -> float:
    return fault_at + min((r.fault_start_s for r in case.roots), default=0.0)


def site_rank(ranking_by_site: Mapping[str, Sequence[str]], root: ExpectedRoot) -> int | None:
    nodes = list(ranking_by_site.get(root.site, ()))
    return nodes.index(root.node) + 1 if root.node in nodes else None


def expected_symptoms(case: BenchmarkCase, alerts: Sequence[FiredAlert], topology: Topology) -> frozenset[str]:
    """Alerting nodes downstream of a root: what a correlating system should mask."""
    roots = [r.node for r in case.roots if r.node in topology]
    return frozenset(
        a.node_id for a in alerts
        if a.node_id and a.node_id in topology and a.node_id not in roots
        and any(topology.is_ancestor(r, a.node_id) for r in roots)
    )


def match_finding(root: ExpectedRoot, findings: Sequence[Finding], topology: Topology) -> Finding | None:
    """The finding about this root's node; else the first finding in the root's site."""
    exact = next((f for f in findings if f.node == root.node), None)
    if exact is not None:
        return exact
    return next((f for f in findings if f.node in topology and topology.node(f.node).site_id == root.site), None)


def mitigation_success(case: BenchmarkCase, outcome: MitigationOutcome | None, topology: Topology) -> bool:
    expected = case.mitigation
    if expected is None or outcome is None or not outcome.actions or outcome.invalid:
        return False
    if expected.action == WORK_ORDER:
        allowed = {expected.target, topology.site_of(expected.target), topology.cabinet_of(expected.target)} - {None}
        return any(action == WORK_ORDER and target in allowed for action, target in outcome.actions)
    return bool(outcome.verified_healthy)


def _mitigation_block(case: BenchmarkCase, topology: Topology, pred: TaskPrediction, onset: float) -> dict[str, Any]:
    outcome = pred.mitigation
    actions = list(outcome.actions) if outcome else []
    return {
        "expected_action": case.mitigation.action if case.mitigation else None,
        "actions": [list(a) for a in actions],
        "action_executed": actions[-1][0] if actions else None,
        "success": mitigation_success(case, outcome, topology),
        "verified_healthy": outcome.verified_healthy if outcome else None,
        "side_effect": bool(outcome and outcome.side_effect_nodes),
        "side_effect_nodes": list(outcome.side_effect_nodes) if outcome else [],
        "invalid": bool(outcome and outcome.invalid),
        # All four task times use physical fault onset, including verification.
        "ttm_seconds": _elapsed(outcome.verified_at, onset) if outcome else None,
    }


def evaluate(
    case: BenchmarkCase, fault_at: float, alerts: Sequence[FiredAlert], topology: Topology, pred: TaskPrediction,
) -> dict[str, Any]:
    onset = fault_onset(case, fault_at)
    positive = not case.negative_control
    detected = bool(pred.detected)
    result: dict[str, Any] = {
        "detection": {"positive": positive, "detected": detected, "is_correct": detected == positive,
                      "ttd_seconds": _elapsed(pred.detected_at, onset) if positive and detected else None},
        "localization": None, "analysis": None, "mitigation": None,
    }
    if pred.mitigation is not None and pred.mitigation.actions:
        result["mitigation"] = _mitigation_block(case, topology, pred, onset)  # negatives too: side effects count
    if not positive or not case.roots:
        return result

    ranks = [site_rank(pred.ranking_by_site, root) for root in case.roots]
    topk = {k: sum(r is not None and r <= k for r in ranks) / len(ranks) for k in TOP_K}
    symptoms = expected_symptoms(case, alerts, topology)
    masked = len(symptoms & set(pred.symptoms)) / len(symptoms) if symptoms else None
    result["localization"] = {
        "expected_roots": [r.node for r in case.roots],
        "predicted_ranking": {site: list(nodes) for site, nodes in pred.ranking_by_site.items()},
        "ranks": ranks,
        **{f"top{k}": value for k, value in topk.items()},
        "is_top1_correct": topk[1] == 1.0,
        "is_top3_correct": topk[3] == 1.0,
        "mrr": sum(1 / r if r else 0.0 for r in ranks) / len(ranks),
        "symptom_masking_rate": masked,
        "symptom_masked": None if masked is None else masked == 1.0,
        "ttl_seconds": _elapsed(pred.localized_at, onset),
    }
    matches = [match_finding(root, pred.findings, topology) for root in case.roots]
    layer_ok = [m is not None and m.layer == r.layer for r, m in zip(case.roots, matches)]
    fault_ok = [m is not None and m.fault_type == r.fault_type for r, m in zip(case.roots, matches)]
    primary = matches[0]
    result["analysis"] = {
        "expected_layer": case.roots[0].layer,
        "predicted_layer": primary.layer if primary else None,
        "layer_correct": layer_ok[0],
        "layer_accuracy": sum(layer_ok) / len(layer_ok),
        "expected_fault": case.roots[0].fault_type,
        "predicted_fault": primary.fault_type if primary else None,
        "fault_correct": fault_ok[0],
        "fault_accuracy": sum(fault_ok) / len(fault_ok),
        "reasoning_score": pred.judge.overall if pred.judge else None,
        "judge": dict(pred.judge.scores) if pred.judge else None,
        "tta_seconds": _elapsed(pred.analysed_at, onset),
    }
    if result["mitigation"] is None:
        result["mitigation"] = _mitigation_block(case, topology, pred, onset)
    return result


# -- summaries over §6 records -------------------------------------------------


def _values(records: Sequence[Mapping[str, Any]], block: str, key: str) -> list[float]:
    out = []
    for record in records:
        section = record["evaluation"].get(block)
        if section is not None and section.get(key) is not None:
            out.append(float(section[key]))
    return out


def detection_counts(records: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    for record in records:
        d = record["evaluation"]["detection"]
        counts[("tp" if d["detected"] else "fn") if d["positive"] else ("fp" if d["detected"] else "tn")] += 1
    return counts


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def detection_f1(records: Sequence[Mapping[str, Any]]) -> float | None:
    c = detection_counts(records)
    return _ratio(2 * c["tp"], 2 * c["tp"] + c["fp"] + c["fn"])


def _scored(values: Sequence[float], *, ci: bool, iters: int, seed: int) -> dict[str, Any]:
    score: dict[str, Any] = {"value": _mean(values), "n": len(values)}
    if ci:
        score["ci95"] = list(bootstrap_ci(values, _mean, iters=iters, seed=seed))
    return score


def block_summary(records: Sequence[Mapping[str, Any]], *, iters: int = 1000, seed: int = 0) -> dict[str, Any]:
    def scored(rows, block, key, ci=False):
        return _scored(_values(rows, block, key), ci=ci, iters=iters, seed=seed)

    c = detection_counts(records)
    located = [r for r in records if r["evaluation"]["localization"] is not None]
    acted = [r for r in records if r["evaluation"]["mitigation"] is not None and r["evaluation"]["mitigation"]["actions"]]
    return {
        "records": len(records),
        "detection": {
            **c,
            "precision": _ratio(c["tp"], c["tp"] + c["fp"]),
            "recall": _ratio(c["tp"], c["tp"] + c["fn"]),
            "f1": detection_f1(records),
            "f1_ci95": list(bootstrap_ci(records, detection_f1, iters=iters, seed=seed)),
            "fpr": _ratio(c["fp"], c["fp"] + c["tn"]),
            "ttd": describe(_values(records, "detection", "ttd_seconds")),
        },
        "localization": {
            "top1": scored(located, "localization", "top1", ci=True),
            "top3": scored(located, "localization", "top3"),
            "top5": scored(located, "localization", "top5"),
            "mrr": scored(located, "localization", "mrr", ci=True),
            "symptom_masking_rate": scored(located, "localization", "symptom_masking_rate"),
            "ttl": describe(_values(located, "localization", "ttl_seconds")),
        },
        "analysis": {
            "layer_accuracy": scored(located, "analysis", "layer_accuracy", ci=True),
            "fault_accuracy": scored(located, "analysis", "fault_accuracy", ci=True),
            "reasoning_score": scored(located, "analysis", "reasoning_score"),
            "tta": describe(_values(located, "analysis", "tta_seconds")),
        },
        "mitigation": {
            "success_rate": scored(located, "mitigation", "success", ci=True),
            "verified_healthy_rate": scored(located, "mitigation", "verified_healthy"),
            "side_effect_rate": scored(acted, "mitigation", "side_effect"),
            "ttm": describe(_values(located, "mitigation", "ttm_seconds")),
        },
        "operations": {key: _mean([r.get("operations", {}).get(key) for r in records]) for key in OPERATION_KEYS},
    }


def _per_case(records: Sequence[Mapping[str, Any]], block: str, key: str) -> dict[str, float]:
    return {r["scenario_id"]: float(r["evaluation"][block][key]) for r in records
            if r["evaluation"].get(block) is not None and r["evaluation"][block].get(key) is not None}


def summarize(records: Sequence[Mapping[str, Any]], *, iters: int = 1000, seed: int = 0) -> dict[str, Any]:
    valid = [r for r in records if r.get("status") == "valid"]
    summary: dict[str, Any] = {}
    for system in sorted({r["system"] for r in valid}):
        mine = [r for r in valid if r["system"] == system]
        def group(attr: str, value: Any, mine=mine) -> list[Mapping[str, Any]]:
            if attr == "family":
                return [r for r in mine if (r.get(attr) or "") == value]
            return [r for r in mine if r.get(attr) == value]

        summary[system] = {
            "overall": block_summary(mine, iters=iters, seed=seed),
            "by_difficulty": {d: block_summary(group("difficulty", d), iters=iters, seed=seed)
                              for d in DIFFICULTIES if group("difficulty", d)},
            "by_family": {f: block_summary(group("family", f), iters=50, seed=seed)
                          for f in sorted({r.get("family") or "" for r in mine})},
        }
    baseline = [r for r in valid if r["system"] == BASELINE]
    for system, block in summary.items():
        if system == BASELINE or not baseline:
            continue
        mine = [r for r in valid if r["system"] == system]
        block["vs_baseline"] = {
            "top1": paired_delta(_per_case(mine, "localization", "top1"), _per_case(baseline, "localization", "top1"), iters=iters, seed=seed),
            "mitigation_success": paired_delta(_per_case(mine, "mitigation", "success"), _per_case(baseline, "mitigation", "success"), iters=iters, seed=seed),
        }
    return summary
