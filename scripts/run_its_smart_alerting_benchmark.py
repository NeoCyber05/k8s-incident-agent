"""ITS Smart Alerting replay/live benchmark CLI (Task 12).

    uv run python scripts/run_its_smart_alerting_benchmark.py --mode replay --seed 7 23 101 --output benchmark/results/smart-alerting.json
    uv run python scripts/run_its_smart_alerting_benchmark.py --mode live --output benchmark/results/smart-alerting-live.json

``--mode replay`` drives Task 3/4/5/6's real pure functions over synthetic,
in-process data -- *algorithm replay evidence*, not a production-gain claim.
Both the "smart" detector (the real seasonal/forecast/outlier algorithms)
and a "static"/baseline comparator are replayed against the identical raw
stream/topology/injected faults for every seed; no numeric "X% improvement"
framing is printed, only the measured per-seed, per-case figures.

``--mode live`` is a *separate*, lower-confidence-of-automation harness: it
checks a locally running Compose stack (worker, Prometheus, Alertmanager,
Postgres, simulator) via env-var-supplied URLs/credentials. If the stack
is not reachable, it reports that plainly and exits non-zero rather than
fabricating a result. It never injects a fake webhook payload as if it were
a live-fired Alertmanager alert.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "src" / "backend"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from aiops_its.benchmarks.its.smart_alerting.replay import (  # noqa: E402
    default_cases,
    replay_case,
    replay_worker_restart,
)
from aiops_its.benchmarks.its.smart_alerting.report import build_report, write_report  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ITS Smart Alerting replay/live benchmark")
    parser.add_argument("--mode", choices=["replay", "live"], default="replay")
    parser.add_argument("--seed", type=int, nargs="+", default=[7, 23, 101])
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "benchmark" / "results" / "smart-alerting-replay.json")
    parser.add_argument("--config", type=Path, default=REPO_ROOT / "config" / "its_smart_benchmark.yaml")
    return parser.parse_args(argv)


def run_replay(seeds: list[int], config_path: Path) -> dict:
    all_results = []
    all_cases = []
    worker_restart_results = []
    for seed in seeds:
        cases = default_cases(seed)
        all_cases.extend(cases)
        for case in cases:
            for detector in ("smart", "static"):
                all_results.append(replay_case(case, detector, "replay", seed))
        worker_restart_results.append(replay_worker_restart())

    report = build_report(all_results, all_cases, mode="replay", seeds=seeds, config_path=str(config_path))
    report["worker_restart"] = [
        {
            "phase_before_gap": r.phase_before_gap,
            "phase_after_gap": r.phase_after_gap,
            "phase_after_resume_without_fresh_normal": r.phase_after_resume_without_fresh_normal,
            "phase_after_fresh_normal": r.phase_after_fresh_normal,
            "closed_during_gap": r.closed_during_gap,
            "closed_on_stale_resume_alone": r.closed_on_stale_resume_alone,
            "synthetic": r.synthetic,
            "provenance": r.provenance,
        }
        for r in worker_restart_results
    ]
    return report


def run_live(output: Path) -> int:
    """Live acceptance pre-check only (see docs/operations/its-smart-alerting.md for the full runbook).

    Reads every credential/URL from the environment -- never hardcoded --
    and refuses to fabricate a result if the stack is unreachable.
    """

    required_env = ["ITS_BENCH_BACKEND_URL", "ITS_BENCH_ALERTMANAGER_URL", "ITS_BENCH_SIMULATOR_URL"]
    missing = [name for name in required_env if not os.getenv(name)]
    report = {
        "metadata": {
            "mode": "live",
            "evidence_level": "pipeline evidence (NOT executed in this run; see notes)",
            "notes": [],
        },
        "executed": False,
    }
    if missing:
        report["metadata"]["notes"].append(
            f"live mode not executed: missing required environment variables {missing}. "
            "This harness refuses to fabricate a live result; see "
            "scripts/accept-its-smart-alerting.ps1 and docs/operations/its-smart-alerting.md "
            "for how to point it at a running docker compose stack."
        )
        write_report(report, output)
        print(json.dumps(report, indent=2))
        print(f"\nLive harness NOT executed (missing env vars): {output}", file=sys.stderr)
        return 2

    import asyncio

    import httpx

    async def probe() -> dict:
        urls = {name: os.environ[name] for name in required_env}
        results = {}
        async with httpx.AsyncClient(timeout=5.0) as client:
            for name, url in urls.items():
                try:
                    response = await client.get(url)
                    results[name] = {"url": url, "reachable": True, "status_code": response.status_code}
                except httpx.HTTPError as exc:
                    results[name] = {"url": url, "reachable": False, "error": str(exc)}
        return results

    probes = asyncio.run(probe())
    report["executed"] = True
    report["probes"] = probes
    unreachable = [name for name, info in probes.items() if not info.get("reachable")]
    if unreachable:
        report["metadata"]["notes"].append(
            f"stack components unreachable: {unreachable}. Full live acceptance "
            "(naturally-firing Alertmanager alert, AlertService incident, recovery "
            "verification, worker-restart scenario) was NOT run."
        )
        write_report(report, output)
        print(json.dumps(report, indent=2))
        return 2

    report["metadata"]["notes"].append(
        "Basic reachability probes passed. Full scripted live acceptance (fault injection, "
        "Alertmanager firing/resolving, incident + evidence attachment, worker-restart) is "
        "scripts/accept-its-smart-alerting.ps1's job, not this probe-only CLI path."
    )
    write_report(report, output)
    print(json.dumps(report, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.mode == "replay":
        report = run_replay(args.seed, args.config)
        write_report(report, args.output)
        print(f"Replay report written: {args.output}")
        for detector_name, cases in report["summary"]["by_detector"].items():
            print(f"\n[{detector_name}]")
            for case_key, entry in cases.items():
                precision = entry["precision"]["value"]
                recall = entry["recall"]["value"]
                mttd = entry["mttd_seconds"]["value"]
                print(
                    f"  {case_key:50s} precision={'n/a' if precision is None else f'{precision:.2f}'} "
                    f"recall={'n/a' if recall is None else f'{recall:.2f}'} "
                    f"mttd_s={'n/a' if mttd is None else f'{mttd:.0f}'}"
                )
        print(
            "\nThis is algorithm replay evidence (synthetic data). It is not a production-gain "
            "claim. See the report's metadata.evidence_level field."
        )
        return 0
    return run_live(args.output)


if __name__ == "__main__":
    raise SystemExit(main())
