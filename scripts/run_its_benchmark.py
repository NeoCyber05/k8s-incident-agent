"""ITS Scientific Benchmark Suite CLI.

    uv run python scripts/run_its_benchmark.py                                  # offline, suite full, 3 repeats
    uv run python scripts/run_its_benchmark.py --suite smoke                    # quick sanity run
    uv run python scripts/run_its_benchmark.py --suite iot                      # 300 cases, one run each
    uv run python scripts/run_its_benchmark.py --category timing negative --repeats 5
    uv run python scripts/run_its_benchmark.py --llm --suite named              # offline + real LLM agent
    uv run python scripts/run_its_benchmark.py --mode live --suite named        # needs the ./scripts/up.ps1 stack
    uv run python scripts/run_its_benchmark.py --mode hardware --hardware-cases rtsp_hang grid_loss

Exit code 0 on a completed run (even with invalid cases), 2 on configuration
or precondition failure (no report is written then).
"""

from __future__ import annotations

import argparse
from collections import Counter
import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "src" / "backend"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


# Settings (LLM keys, tokens) are read at import time, so .env must be loaded first.
load_dotenv(REPO_ROOT / ".env")

import httpx  # noqa: E402

from aiops_its.benchmarks.its.catalog import (  # noqa: E402
    SUITES,
    BenchmarkConfigError,
    Selection,
    lab_twin_topology,
    load_benchmark_config,
    select_cases,
    twin_cases,
)
from aiops_its.benchmarks.its.hardware import HardwareDriver, lab_publisher_from_env  # noqa: E402
from aiops_its.benchmarks.its.live import LiveDriver, LiveSettings, PreconditionError  # noqa: E402
from aiops_its.benchmarks.its.metrics import aggregate  # noqa: E402
from aiops_its.benchmarks.its.models import AIOPS, CATEGORIES, SYSTEM_ORDER, RunResult  # noqa: E402
from aiops_its.benchmarks.its.offline import OfflineDriver  # noqa: E402
from aiops_its.benchmarks.its.report import write_report  # noqa: E402
from aiops_its.benchmarks.its.rules import UNSUPPORTED_RULES  # noqa: E402
from aiops_its.its.topology import Topology, default_topology_path, load_topology  # noqa: E402
from aiops_its.its.fleet import fleet_metadata  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ITS Scientific Benchmark Suite")
    parser.add_argument("--mode", choices=["offline", "live", "hardware", "both"], default=None)
    parser.add_argument("--suite", choices=list(SUITES), default=None)
    parser.add_argument('--fleet-profile', choices=['small', 'city', 'stress'], default=None)
    parser.add_argument("--scenarios", nargs="+", help="case ids or prefixes, e.g. power_fail gen/uplink_cut")
    parser.add_argument("--category", nargs="+", choices=list(CATEGORIES))
    parser.add_argument("--repeats", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--llm", action="store_true", help="offline: run the real LLM incident agent per incident")
    parser.add_argument("--model", default=None, help="LiteLLM model id (default: LLM_MODEL)")
    parser.add_argument("--systems", nargs="+", choices=list(SYSTEM_ORDER))
    parser.add_argument("--hardware-cases", nargs="+")
    parser.add_argument("--dry-run", action="store_true", help="hardware: print the plan without waiting")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "benchmark" / "results")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--backend-url", default=os.getenv("ITS_BENCH_BACKEND_URL", "http://localhost:8000"))
    parser.add_argument("--simulator-url", default=os.getenv("ITS_BENCH_SIMULATOR_URL", "http://localhost:9106"))
    parser.add_argument("--alertmanager-url", default=os.getenv("ITS_BENCH_ALERTMANAGER_URL", "http://localhost:9093"))
    parser.add_argument("--rca-metrics-url", default=os.getenv("ITS_BENCH_RCA_METRICS_URL", "http://localhost:9101/metrics"))
    parser.add_argument("--gateway-url", default=os.getenv("ITS_BENCH_GATEWAY_URL", "http://localhost:9108"))
    parser.add_argument("--timeout", type=float, default=180.0, help="live/hardware MTTD timeout in seconds")
    return parser.parse_args(argv)


def live_settings(args: argparse.Namespace) -> LiveSettings:
    return LiveSettings(
        backend_url=args.backend_url.rstrip("/"),
        simulator_url=args.simulator_url.rstrip("/"),
        alertmanager_url=args.alertmanager_url.rstrip("/"),
        rca_metrics_url=args.rca_metrics_url or None,
        gateway_url=args.gateway_url.rstrip("/"),
        simulator_token=os.getenv("ITS_SIMULATOR_TOKEN", ""),
        actions_token=os.getenv("ACTIONS_OPERATOR_TOKEN", ""),
        timeout_s=args.timeout,
    )


def print_progress(result: RunResult) -> None:
    aiops = result.verdicts.get(AIOPS)
    top = ""
    if aiops is not None and result.case.roots:
        root = result.case.roots[0]
        top = f" top1={aiops.ranking.get(root.site, ('-',))[0]} (kỳ vọng {root.node})"
    reason = f" ({result.reason})" if result.reason else ""
    print(f"[{result.mode}] {result.case.case_id} #{result.repeat}: {result.status}{reason}{top}", flush=True)


async def run_modes(
    mode: str, selection: Selection, config, topology: Topology, args: argparse.Namespace
) -> list[RunResult]:
    runs: list[RunResult] = []
    if mode in ("offline", "both"):
        llm = None
        if args.llm:
            from aiops_its.benchmarks.its.llm_rca import LlmRca

            llm = LlmRca(args.model)
        driver = OfflineDriver(config, topology=topology, llm=llm, progress=print_progress)
        runs += await driver.run(selection.cases, selection.repeats)
    if mode in ("live", "both"):
        async with httpx.AsyncClient(timeout=30.0) as client:
            driver = LiveDriver(live_settings(args), topology, client=client, progress=print_progress)
            runs += await driver.run(selection.cases, selection.repeats)
    if mode == "hardware":
        lab = lab_twin_topology(config)
        async with httpx.AsyncClient(timeout=30.0) as client:
            driver = HardwareDriver(
                live_settings(args),
                lab,
                client=client,
                publish=None if args.dry_run else lab_publisher_from_env(),
                dry_run=args.dry_run,
                progress=print_progress,
            )
            runs += await driver.run(selection.cases, selection.repeats)
        if not args.dry_run:
            wanted = {case.case_id.split("/", 1)[1] for case in selection.cases}
            twins = [case for case in twin_cases(config, lab) if case.twin_of in wanted]
            runs += await OfflineDriver(config, topology=topology, progress=print_progress).run(twins, 1)
    return runs


def git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args(argv)
    suite = args.suite or ("hardware" if args.mode == "hardware" else "full")
    mode = args.mode or ("hardware" if suite == "hardware" else "offline")
    if suite == "iot" and mode != "offline":
        print("Suite iot hiện chỉ hỗ trợ offline replay; chưa có adapter live cho metric profiles.", file=sys.stderr)
        return 2
    if (mode == "hardware") != (suite == "hardware"):
        print("--mode hardware chỉ chạy với --suite hardware (và ngược lại).", file=sys.stderr)
        return 2

    config = load_benchmark_config(args.config)
    topology = load_topology(default_topology_path(), profile=args.fleet_profile)
    try:
        selection = select_cases(
            config,
            topology,
            suite,
            scenarios=args.scenarios,
            categories=args.category,
            hardware_names=args.hardware_cases,
            seed=args.seed,
            repeats=args.repeats,
        )
    except BenchmarkConfigError as exc:
        print(f"Cấu hình benchmark không hợp lệ: {exc}", file=sys.stderr)
        return 2
    if mode in ("live", "both") and suite == "full":
        print("Cảnh báo: live chỉ chạy các ca named (~3 phút/ca); ca sinh tự động sẽ bị bỏ qua.", flush=True)

    started = datetime.now(timezone.utc)
    try:
        runs = asyncio.run(run_modes(mode, selection, config, topology, args))
    except PreconditionError as exc:
        print(f"Điều kiện tiên quyết không đạt: {exc}", file=sys.stderr)
        return 2

    systems = [s for s in (args.systems or SYSTEM_ORDER) if any(s in run.verdicts for run in runs)]
    systems = systems or list(args.systems or SYSTEM_ORDER[:3])  # e.g. a dry run: every case skipped
    aggregates = aggregate(runs, systems, config.pricing)
    from aiops_its.platform_kernel.config import settings

    lab = lab_twin_topology(config) if any(case.source in ('hardware', 'twin') for case in selection.cases) else None
    scoped_fleets = {}
    if mode != 'hardware' and any(case.source not in ('hardware', 'twin') for case in selection.cases):
        scoped_fleets['demo'] = fleet_metadata(topology, args.fleet_profile)
    if lab is not None:
        scoped_fleets['hardware_lab'] = fleet_metadata(lab, 'hardware_lab')
    metadata = {
        'fleet': scoped_fleets.get('demo') or scoped_fleets['hardware_lab'],
        'fleet_by_scope': scoped_fleets,
        "generated_at": started.isoformat(timespec="seconds"),
        "git_sha": git_sha(),
        "mode": mode,
        "suite": suite,
        "seed": args.seed if args.seed is not None else config.seed,
        "repeats": selection.repeats,
        "cases": len(selection.cases),
        "systems": systems,
        "model": (args.model or settings.LLM_MODEL) if (args.llm or mode != "offline") else None,
        "unsupported_rules": sorted(UNSUPPORTED_RULES),
        "dropped_cases": [{"case_id": case_id, "reason": reason} for case_id, reason in selection.dropped],
        "pricing": config.pricing,
    }
    from aiops_its.benchmarks.its.iot import intervention_fingerprint
    device_coverage: Counter[str] = Counter()
    for case in selection.cases:
        case_topology = lab if case.source in ('hardware', 'twin') else topology
        device_coverage.update({case_topology.node(s.target).device_type for s in case.steps if s.target in case_topology and case_topology.node(s.target).kind == "device"})
    metadata.update({
        "evidence_level": "synthetic_replay" if mode == "offline" else "live_pipeline_or_hardware",
        "seed_offsets": [7919 * i for i in range(selection.repeats)],
        "scoring_version": 2,
        "localization_target": "node_only",
        "localization_timing": "first_notification_plus_30s" if mode == "offline" else "live_result",
        "llm_evidence_mode": "deterministic_topology_assisted" if args.llm else None,
        "coverage": {
            "unique_interventions": len({intervention_fingerprint(c) for c in selection.cases}),
            "difficulty": dict(Counter(c.difficulty for c in selection.cases)),
            "observation_kind": dict(Counter(c.observation_kind for c in selection.cases)),
            "device_types": dict(device_coverage),
        },
    })
    out = args.output_dir / f"its-{started.strftime('%Y%m%dT%H%M%SZ')}"
    write_report(out, runs, aggregates, metadata, systems)

    print("\nTop-1 định vị node / giảm nhiễu theo hệ thống:")
    for system in systems:
        summary = aggregates["overall"][system]
        top1 = summary["top1"]["value"]
        noise = summary["noise_reduction"]["value"]
        print(
            f"  {system:24s} top1={'n/a' if top1 is None else f'{top1 * 100:.1f}%'}"
            f" noise={'n/a' if noise is None else f'{noise * 100:.1f}%'} runs={summary['runs']}"
        )
    print(f"\nKết quả: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
