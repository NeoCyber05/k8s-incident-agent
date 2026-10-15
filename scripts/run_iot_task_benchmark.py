"""IoT AIOps four-task benchmark (iot2): Detection → Localization → Analysis → Mitigation.

    uv run python scripts/run_iot_task_benchmark.py                                    # 300 cases, streaming + scripted agent
    uv run python scripts/run_iot_task_benchmark.py --per-family 3 --systems baseline_alertmanager --no-scripted
    uv run python scripts/run_iot_task_benchmark.py --llm-model openrouter/z-ai/glm-5.3-flash \
        --judge-model gemini/gemini-2.5-flash --agent-per-family 4

Exit code 0 on a completed run, 2 on configuration errors.
"""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
from multiprocessing import get_context
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from run_its_benchmark import REPO_ROOT  # noqa: F401  (loads .env and puts src/backend on sys.path)

from aiops_its.benchmarks.its.agents import LlmReactAgent, ScriptedTopologyAgent
from aiops_its.benchmarks.its.catalog import BenchmarkConfigError, load_benchmark_config
from aiops_its.benchmarks.its.iot2 import generate_iot2_cases, iot2_topology, stratified_sample
from aiops_its.benchmarks.its.judge import LlmJudge
from aiops_its.benchmarks.its.task_eval import summarize
from aiops_its.benchmarks.its.task_report import write_outputs
from aiops_its.benchmarks.its.task_runner import STREAMING_SYSTEMS, IotTaskRunner


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="IoT AIOps four-task benchmark (iot2)")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--sites", type=_positive_int, default=40)
    parser.add_argument("--workers", type=_positive_int, default=1,
                        help="local offline case processes (default: 1; LLM/judge require 1)")
    parser.add_argument("--per-family", type=_positive_int, help="stratified sample size per family (default: all 300)")
    parser.add_argument("--systems", nargs="*", choices=list(STREAMING_SYSTEMS), default=list(STREAMING_SYSTEMS))
    parser.add_argument("--no-scripted", action="store_true")
    parser.add_argument("--llm-model", type=_model)
    parser.add_argument("--agent-per-family", type=_positive_int, default=4,
                        help="LLM cases per family (default: 4; 14 families = 56 cases)")
    parser.add_argument("--judge-model", type=_model)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    error = _configuration_error(args)
    if error:
        parser.error(error)
    return args


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _model(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("model must not be blank")
    return value.strip()


def _configuration_error(args: argparse.Namespace) -> str | None:
    for name in ("sites", "agent_per_family", "per_family", "workers"):
        value = getattr(args, name)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
            return f"--{name.replace('_', '-')} must be a positive integer"
    if any(system not in STREAMING_SYSTEMS for system in args.systems):
        return "unknown streaming system"
    if len(set(args.systems)) != len(args.systems):
        return "--systems must not contain duplicates"
    if args.judge_model and not args.llm_model:
        return "--judge-model requires --llm-model"
    if args.judge_model and args.judge_model == args.llm_model:
        return "--judge-model must differ from --llm-model (self-preference bias)"
    if args.workers > 1 and (args.llm_model or args.judge_model):
        return "--workers > 1 supports local offline systems and scripted agents only"
    if not args.systems and args.no_scripted and not args.llm_model:
        return "select at least one streaming system or agent"
    return None


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


_WORKER_RUNNER: IotTaskRunner | None = None


def _initialize_worker(config, topology, run_id: str, systems: tuple[str, ...], scripted: bool) -> None:
    """Construct process-local objects; provider clients/callbacks never cross the boundary."""
    global _WORKER_RUNNER
    _WORKER_RUNNER = IotTaskRunner(config, topology, run_id=run_id, systems=systems,
                                 agents=[ScriptedTopologyAgent()] if scripted else [])


def _run_worker_case(case) -> list[dict]:
    if _WORKER_RUNNER is None:
        raise RuntimeError("offline worker was not initialized")
    return asyncio.run(_WORKER_RUNNER.run_case(case))


async def main(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    error = _configuration_error(args)
    if error:
        print(f"config error: {error}", file=sys.stderr)
        return 2
    try:
        config = load_benchmark_config()
        topology = iot2_topology(n_sites=args.sites)
        cases = generate_iot2_cases(topology, args.seed)
        if args.per_family is not None:
            cases = stratified_sample(cases, args.per_family, args.seed)
        judge = LlmJudge(args.judge_model) if args.judge_model else None
        agents = [] if args.no_scripted else [ScriptedTopologyAgent()]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run_id = f"iot2-{stamp}-{uuid4().hex[:8]}"
        workers = min(args.workers, len(cases))
        runner = (IotTaskRunner(config, topology, run_id=run_id, systems=args.systems, agents=agents)
                  if workers == 1 else None)
        llm_runner, llm_cases = None, set()
        if args.llm_model:
            llm_runner = IotTaskRunner(config, topology, run_id=run_id, systems=(),
                                      agents=[LlmReactAgent(args.llm_model)], judge=judge)
            llm_cases = {c.case_id for c in stratified_sample(cases, args.agent_per_family, args.seed)}
    except BenchmarkConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    out = args.output or REPO_ROOT / "benchmark" / "results" / run_id
    out.mkdir(parents=True, exist_ok=True)
    records = []
    with (out / "results.jsonl").open("w", encoding="utf-8") as stream:
        def append_batch(batch):
            records.extend(batch)
            for record in batch:
                stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            stream.flush()

        if workers > 1:
            with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"),
                                     initializer=_initialize_worker,
                                     initargs=(config, topology, run_id, tuple(args.systems), not args.no_scripted)) as pool:
                # map yields in input order, even if later cases finish first.
                for index, (case, batch) in enumerate(zip(cases, pool.map(_run_worker_case, cases)), 1):
                    append_batch(batch)
                    print(f"[{index}/{len(cases)}] {case.case_id}", flush=True)
        else:
            for index, case in enumerate(cases, 1):
                append_batch(await runner.run_case(case))
                if llm_runner is not None and case.case_id in llm_cases:
                    append_batch(await llm_runner.run_case(case))
                print(f"[{index}/{len(cases)}] {case.case_id}", flush=True)
    meta = {"run_id": run_id, "commit": _commit(), "seed": args.seed, "sites": args.sites, "cases": len(cases),
            "systems": ",".join(args.systems), "scripted_agent": not args.no_scripted,
            "llm_model": args.llm_model or "none", "llm_cases": len(llm_cases), "judge_model": args.judge_model or "none",
            "evidence_level": "synthetic_replay", "workers": workers}
    summary = summarize(records)
    meta["elapsed_wall_seconds"] = round(time.perf_counter() - started, 6)
    write_outputs(out, records, summary, meta, write_records=False)
    print(f"report: {out / 'summary.md'}")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main(parse_args())))
