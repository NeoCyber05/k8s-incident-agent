"""CLI to evaluate the VietOps agent through the official AIOpsLab Orchestrator."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "src" / "backend"
AIOPSLAB_ROOT = REPO_ROOT / "AIOpsLab"

for path in (str(BACKEND_SRC), str(AIOPSLAB_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)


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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run VietOps against AIOpsLab problems.")
    parser.add_argument(
        "--problems",
        nargs="+",
        default=None,
        help="Problem IDs (default: Hotel Reservation detection, localization, analysis)",
    )
    parser.add_argument(
        "--family",
        choices=["default", "mitigation"],
        default=None,
        help="Run a preset problem family (e.g. mitigation)",
    )
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument(
        "--allow-write",
        action="store_true",
        help="Allow write actions (required for mitigation)",
    )
    parser.add_argument(
        "--stub",
        action="store_true",
        help="Use the deterministic Detection stub instead of the LLM",
    )
    parser.add_argument(
        "--engine",
        choices=["gala_plus", "llm", "fcadl", "prometheus", "static", "stub"],
        default="gala_plus",
        help="Decision engine to use (default: gala_plus)",
    )
    parser.add_argument(
        "--output-prefix",
        default=None,
        help="Unique basename for summary files (default: timestamped benchmark run)",
    )
    parser.add_argument(
        "--approve-command",
        action="append",
        default=[],
        help="Approve exactly this single shell write for the current benchmark run",
    )
    return parser.parse_args()


async def main() -> int:
    load_dotenv(REPO_ROOT / ".env")
    args = parse_args()
    if os.name == "nt" and not os.environ.get("AIOPSLAB_SKIP_OPENEBS"):
        os.environ["AIOPSLAB_SKIP_OPENEBS"] = "1"
    if not os.environ.get("AIOPSLAB_SKIP_PROMETHEUS"):
        os.environ["AIOPSLAB_SKIP_PROMETHEUS"] = "1"

    from k8s_incident_agent.agent.benchmark.runner import (
        DEFAULT_PROBLEMS,
        MITIGATION_PROBLEMS,
        run_problem,
        summarize_payload,
        write_summary,
    )
    from k8s_incident_agent.platform_kernel.config import settings

    # The official orchestrator owns fault injection, workload and recovery.
    # Starting a runtime scenario in parallel would mutate the same target twice.
    runtime = None

    if args.problems:
        problems = tuple(args.problems)
    elif args.family == "mitigation":
        problems = MITIGATION_PROBLEMS
    else:
        problems = DEFAULT_PROBLEMS

    allow_write = args.allow_write
    if any("-mitigation-" in p for p in problems) and not allow_write:
        raise SystemExit("Mitigation requires explicit --allow-write")

    rows = []
    exit_code = 0
    results_dir = AIOPSLAB_ROOT / "aiopslab" / "data" / "results"
    model = "gala_plus_metric_adapter" if args.engine == "gala_plus" else (
        args.engine if args.engine != "llm" and not args.stub else (None if args.stub else settings.LLM_MODEL)
    )
    from datetime import datetime, timezone
    prefix = args.output_prefix or f"vietops-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"

    for problem_id in problems:
        print(f"== Running {problem_id} with engine={args.engine} ==")
        payload = await run_problem(
            problem_id,
            max_steps=args.max_steps,
            stub=args.stub,
            engine=args.engine,
            allow_write=allow_write,
            approved_commands=args.approve_command,
            runtime=runtime,
        )
        row = summarize_payload(payload)
        rows.append(row)
        print(row)
        if payload.get("failure") or row["score"] in {"failed", "Incorrect", "Invalid Format", "unknown", "0.0"}:
            exit_code = 1
        summary_path = write_summary(rows, results_dir, model=model, prefix=prefix)

    print(f"Final summary written to {summary_path}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
