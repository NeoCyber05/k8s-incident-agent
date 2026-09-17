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
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument(
        "--stub",
        action="store_true",
        help="Use the deterministic Detection stub instead of the LLM",
    )
    return parser.parse_args()


async def main() -> int:
    load_dotenv(REPO_ROOT / ".env")
    args = parse_args()
    if os.name == "nt" and not os.environ.get("AIOPSLAB_SKIP_OPENEBS"):
        os.environ["AIOPSLAB_SKIP_OPENEBS"] = "1"
    if args.stub and not os.environ.get("AIOPSLAB_SKIP_PROMETHEUS"):
        os.environ["AIOPSLAB_SKIP_PROMETHEUS"] = "1"

    from aiops_its.agent.benchmark.runner import (
        DEFAULT_PROBLEMS,
        run_problem,
        summarize_payload,
        write_summary,
    )
    from aiops_its.platform_kernel.config import settings

    runtime = None
    try:
        from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient

        runtime_url = getattr(settings, "AIOPSLAB_RUNTIME_URL", None) or os.getenv("AIOPSLAB_RUNTIME_URL")
        if runtime_url:
            runtime = AIOpsLabRuntimeClient(runtime_url)
    except Exception:
        runtime = None

    problems = tuple(args.problems) if args.problems else DEFAULT_PROBLEMS
    rows = []
    exit_code = 0
    for problem_id in problems:
        print(f"== Running {problem_id} ==")
        payload = await run_problem(
            problem_id,
            max_steps=args.max_steps,
            stub=args.stub,
            runtime=runtime,
        )
        row = summarize_payload(payload)
        rows.append(row)
        print(row)
        if payload.get("failure"):
            exit_code = 1

    results_dir = AIOPSLAB_ROOT / "aiopslab" / "data" / "results"
    model = None if args.stub else settings.LLM_MODEL
    summary_path = write_summary(rows, results_dir, model=model)
    print(f"Summary written to {summary_path}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
