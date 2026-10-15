"""Pure metric functions over benchmark runs (no I/O; see spec §8)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
import math
import statistics
from typing import Any

from aiops_its.benchmarks.its.models import AIOPS, AIOPS_LLM, BASELINE, BenchmarkCase, LlmUsage, RunResult, SystemVerdict

Score = dict[str, Any]  # {"value": float | None, "n": int, "std": float | None}


def valid_runs(runs: Iterable[RunResult]) -> list[RunResult]:
    return [run for run in runs if run.status == "valid"]


def percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100.0
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def describe(values: Sequence[float]) -> dict[str, Any]:
    values = [float(value) for value in values]
    return {
        "n": len(values),
        "mean": statistics.fmean(values) if values else None,
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "std": statistics.stdev(values) if len(values) > 1 else None,
    }


# -- per-run metrics -----------------------------------------------------------


def topk(verdict: SystemVerdict, case: BenchmarkCase, k: int) -> float | None:
    if not case.roots:
        return None
    hits = [root.node in verdict.ranking.get(root.site, ())[:k] for root in case.roots]
    return sum(hits) / len(hits)


def root_recall(verdict: SystemVerdict, case: BenchmarkCase) -> float | None:
    if not case.roots:
        return None
    return sum(root.node in verdict.notified_nodes for root in case.roots) / len(case.roots)


def incidents_ok(verdict: SystemVerdict, case: BenchmarkCase) -> bool | None:
    checks = []
    if case.expect_incidents is not None:
        checks.append(verdict.incidents == case.expect_incidents)
    if case.max_incidents is not None:
        checks.append(verdict.incidents <= case.max_incidents)
    if case.symptoms_min:
        checks.append(verdict.symptoms >= case.symptoms_min)
    return all(checks) if checks else None


def is_false_root_case(case: BenchmarkCase) -> bool:
    return case.category == "negative" or case.negative_control


def false_root(verdict: SystemVerdict, case: BenchmarkCase) -> bool | None:
    if not is_false_root_case(case):
        return None
    if not case.roots:
        allowed = case.max_incidents if case.max_incidents is not None else (case.expect_incidents or 0)
        return verdict.incidents > allowed
    expected: dict[str, set[str]] = {}
    for root in case.roots:
        expected.setdefault(root.site, set()).add(root.node)
    return any(nodes and nodes[0] not in expected.get(site, set()) for site, nodes in verdict.ranking.items())


def mttd(run: RunResult, system: str) -> float | None:
    verdict = run.verdicts.get(system)
    if verdict is None or verdict.detected_at is None:
        return None
    return verdict.detected_at - run.fault_at


def mttr(run: RunResult) -> float | None:
    outcome = run.remediation
    if outcome is None or not outcome.recovered or outcome.approved_at is None or outcome.verified_at is None:
        return None
    return outcome.verified_at - outcome.approved_at


def llm_cost_usd(usage: LlmUsage, pricing: Mapping[str, Mapping[str, float]]) -> float | None:
    price = pricing.get(usage.model)
    if price is None:
        return None
    return usage.input_tokens / 1e6 * price["input"] + usage.output_tokens / 1e6 * price["output"]


# -- aggregation ---------------------------------------------------------------


def localization_verdict(run: RunResult, system: str) -> SystemVerdict:
    verdict = run.verdicts[system]
    if run.localization_at_first_decision or run.case.case_id.startswith("iot/"):
        return replace(verdict, ranking=run.initial_rankings.get(system, {}))
    return verdict


def localization_case(run: RunResult, system: str) -> BenchmarkCase:
    if not (run.localization_at_first_decision or run.case.case_id.startswith("iot/")):
        return run.case
    deadlines = run.decision_at.get(system, {})
    roots = tuple(r for r in run.case.roots if r.site not in deadlines
                  or run.fault_at + r.fault_start_s <= deadlines[r.site])
    return replace(run.case, roots=roots)


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def score(runs: Sequence[RunResult], fn: Callable[[RunResult], Any]) -> Score:
    by_repeat: dict[int, list[float]] = {}
    values: list[float] = []
    for run in runs:
        value = _as_float(fn(run))
        if value is None:
            continue
        values.append(value)
        by_repeat.setdefault(run.repeat, []).append(value)
    if not values:
        return {"value": None, "n": 0, "std": None}
    means = [statistics.fmean(items) for items in by_repeat.values()]
    return {"value": statistics.fmean(values), "n": len(values), "std": statistics.stdev(means) if len(means) > 1 else None}


def noise_reduction(runs: Sequence[RunResult], system: str) -> Score:
    paired = [run for run in valid_runs(runs) if system in run.verdicts and BASELINE in run.verdicts]
    baseline = sum(run.verdicts[BASELINE].notifications for run in paired)
    if not paired or baseline == 0:
        return {"value": None, "n": len(paired), "std": None}
    total = sum(run.verdicts[system].notifications for run in paired)
    return {"value": 1.0 - total / baseline, "n": len(paired), "std": None}


def system_summary(runs: Sequence[RunResult], system: str) -> dict[str, Any]:
    present = [run for run in valid_runs(runs) if system in run.verdicts]

    def per(fn: Callable[[SystemVerdict, BenchmarkCase], Any]) -> Score:
        return score(present, lambda run: fn(run.verdicts[system], run.case))

    detections = [value for value in (mttd(run, system) for run in present) if value is not None]
    def initial_topk(run: RunResult, k: int) -> float | None:
        return topk(localization_verdict(run, system), localization_case(run, system), k)

    return {
        "cases": len({run.case.case_id for run in present}),
        "runs": len(present),
        "notifications": sum(run.verdicts[system].notifications for run in present),
        "top1": score(present, lambda run: initial_topk(run, 1)),
        "top3": score(present, lambda run: initial_topk(run, 3)),
        # The bounded LLM is one-shot; no later synthesis was performed.
        "converged_top1": per(lambda v, c: None if system == AIOPS_LLM else topk(v, c, 1)),
        "converged_top3": per(lambda v, c: None if system == AIOPS_LLM else topk(v, c, 3)),
        "root_recall": per(root_recall),
        "noise_reduction": noise_reduction(present, system),
        "incident_accuracy": per(incidents_ok),
        "false_root_rate": per(false_root),
        "mttd": describe(detections),
        "detection": detection_summary(present, system),
        "event_detection": event_detection_summary(present, system),
    }


def event_detection_summary(runs: Sequence[RunResult], system: str) -> dict[str, Any]:
    """Case-level event detection; separate from root localization and device health.

    A long data outage with an expected stale-data alert is a positive event.
    A brief gap with no expected alarm is a negative control, not a zero reading.
    """
    counts = {"tp": 0, "fn": 0, "fp": 0, "tn": 0}
    for run in runs:
        case = run.case
        if not case.expect_alerts and not case.roots and case.expect_incidents != 0:
            continue  # No binary expectation supplied (e.g. legacy max-incident cases).
        expected = bool(case.expect_alerts or case.roots)
        detected = run.verdicts[system].notifications > 0
        counts[("tp" if detected else "fn") if expected else ("fp" if detected else "tn")] += 1
    tp, fn, fp, tn = (counts[k] for k in ("tp", "fn", "fp", "tn"))
    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None
    return {**counts, "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
            "f1": ratio(2 * tp, 2 * tp + fp + fn), "false_positive_rate": ratio(fp, fp + tn)}


def detection_summary(runs: Sequence[RunResult], system: str) -> dict[str, Any]:
    """Expected fault detection: match node, alert class and declared metric.

    Each expected root contributes one TP or FN. Unmatched notified observations
    contribute FPs, deduplicated by node/metric (not scrape count or severity).
    Negative controls contribute one FP or TN per case. Event presence is reported
    separately; it cannot stand in for a correctly identified fault.
    """
    counts = {"tp": 0, "fn": 0, "fp": 0, "tn": 0}
    for run in runs:
        case, verdict = run.case, run.verdicts[system]
        if not case.expect_alerts and not case.roots and case.expect_incidents != 0:
            continue
        if not case.roots and not case.expect_alerts:
            counts["fp" if verdict.notifications else "tn"] += 1
            continue
        observed = [a for a in run.alerts if a.fired_at >= run.fault_at
                    and (a.alert_id in verdict.notified_alert_ids if verdict.notified_alert_ids is not None
                         else a.node_id in verdict.notified_nodes or a.node_id is None)]
        matched: set[str] = set()
        if case.roots:
            for root in case.roots:
                hits = [a for a in observed if a.node_id == root.node and a.site == root.site
                        and a.name in root.alerts and a.fired_at >= run.fault_at + root.fault_start_s
                        and (root.metric is None or a.labels.get("metric") == root.metric)
                        and (root.meaning is None or a.labels.get("meaning") == root.meaning)]
                counts["tp" if hits else "fn"] += 1
                matched.update(a.alert_id for a in hits)
        else:
            hits = [a for a in observed if a.name in case.expect_alerts]
            counts["tp" if hits else "fn"] += 1
            matched.update(a.alert_id for a in hits)
        matched_keys = {(a.node_id, a.labels.get("metric")) for a in observed if a.alert_id in matched}
        unmatched = {(a.node_id, a.labels.get("metric")) for a in observed
                     if a.alert_id not in matched and (a.node_id, a.labels.get("metric")) not in matched_keys}
        counts["fp"] += len(unmatched)
        if verdict.notifications and not observed:
            counts["fp"] += verdict.notifications  # no evidence to substantiate the notification
    tp, fn, fp, tn = (counts[k] for k in ("tp", "fn", "fp", "tn"))
    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None
    controls = event_detection_summary([r for r in runs if not r.case.roots and not r.case.expect_alerts], system)
    return {**counts, "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
            "f1": ratio(2 * tp, 2 * tp + fp + fn), "false_positive_rate": controls["false_positive_rate"]}


def operations_summary(runs: Sequence[RunResult], pricing: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
    valid = valid_runs(runs)
    remediated = [run for run in valid if run.remediation is not None and run.case.remediation is not None]
    expecting = [run for run in remediated if run.case.remediation.expect_recovered and run.case.remediation.approve]
    usages = [run.llm for run in valid if run.llm is not None and run.llm.calls]
    costs = [cost for cost in (llm_cost_usd(usage, pricing) for usage in usages) if cost is not None]
    return {
        "mttr": describe([value for value in (mttr(run) for run in remediated) if value is not None]),
        "recovery_rate": score(expecting, lambda run: run.remediation.recovered),
        "verification_accuracy": score(remediated, lambda run: run.remediation.verdict_correct),
        "proposal_accuracy": score(remediated, lambda run: run.remediation.proposed),
        "rca_runs": len(usages),
        "tokens_in": statistics.fmean(u.input_tokens for u in usages) if usages else None,
        "tokens_out": statistics.fmean(u.output_tokens for u in usages) if usages else None,
        "usd_per_rca": statistics.fmean(costs) if costs else None,
        "latency": describe([usage.latency_s for usage in usages]),
    }


def _listing(runs: Iterable[RunResult], status: str) -> list[dict[str, Any]]:
    return [
        {"case_id": run.case.case_id, "mode": run.mode, "repeat": run.repeat, "status": run.status, "reason": run.reason}
        for run in runs
        if run.status == status
    ]


def _grouped(runs: Sequence[RunResult], systems: Sequence[str], key: Callable[[RunResult], str]) -> dict[str, Any]:
    groups: dict[str, list[RunResult]] = {}
    for run in valid_runs(runs):
        groups.setdefault(key(run), []).append(run)
    return {name: {system: system_summary(items, system) for system in systems} for name, items in sorted(groups.items())}


def aggregate(
    runs: Sequence[RunResult], systems: Sequence[str], pricing: Mapping[str, Mapping[str, float]]
) -> dict[str, Any]:
    return {
        "overall": {system: system_summary(runs, system) for system in systems},
        "operations": operations_summary(runs, pricing),
        "by_category": _grouped(runs, systems, lambda run: run.case.category),
        "by_difficulty": _grouped(runs, systems, lambda run: run.case.difficulty),
        "by_observation_kind": _grouped(runs, systems, lambda run: run.case.observation_kind),
        "hardware_pairs": hardware_pairs(runs),
        "invalid": _listing(runs, "invalid"),
        "skipped": _listing(runs, "skipped"),
    }


def _pair_side(runs: Sequence[RunResult]) -> dict[str, Any]:
    summary = system_summary(runs, AIOPS)
    return {
        "runs": summary["runs"],
        "top1": summary["top1"]["value"],
        "notifications": summary["notifications"],
        "mttd": summary["mttd"]["mean"],
        "mttr": operations_summary(runs, {})["mttr"]["mean"],
    }


def hardware_pairs(runs: Sequence[RunResult]) -> list[dict[str, Any]]:
    """Each hw/<name> case next to its offline twin/<name> (sim vs real)."""
    real: dict[str, list[RunResult]] = {}
    twins: dict[str, list[RunResult]] = {}
    for run in valid_runs(runs):
        if run.case.source == "hardware":
            real.setdefault(run.case.case_id.split("/", 1)[1], []).append(run)
        elif run.case.source == "twin" and run.case.twin_of:
            twins.setdefault(run.case.twin_of, []).append(run)
    return [
        {"case": name, "real": _pair_side(real[name]), "twin": _pair_side(twins[name])}
        for name in sorted(set(real) & set(twins))
    ]
