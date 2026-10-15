"""CLI boundaries and durable progress, with no provider or replay calls."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import subprocess
from types import SimpleNamespace

import pytest


def _cli():
    scripts = Path(__file__).resolve().parents[3] / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        spec = importlib.util.spec_from_file_location("iot_task_cli", scripts / "run_iot_task_benchmark.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(scripts))


@pytest.mark.parametrize("argv", [
    ["--sites", "0"], ["--sites", "-1"], ["--per-family", "0"],
    ["--per-family", "-1"], ["--agent-per-family", "0"],
    ["--systems", "invalid"], ["--systems", "--no-scripted"],
    ["--llm-model", "x", "--judge-model", "x"], ["--judge-model", "x"],
    ["--llm-model", ""],
])
def test_invalid_configuration_exits_two(argv):
    cli = _cli()
    with pytest.raises(SystemExit) as error:
        cli.parse_args(argv)
    assert error.value.code == 2


def test_defaults_and_llm_only_selection():
    cli = _cli()
    args = cli.parse_args([])
    assert args.sites == 40 and len(args.systems) == 3
    assert args.agent_per_family == 4 and not args.no_scripted
    assert cli.parse_args(["--systems", "--no-scripted", "--llm-model", "provider/model"]).systems == []


def test_config_loading_failure_returns_two(monkeypatch, tmp_path):
    cli = _cli()
    def bad_config():
        raise cli.BenchmarkConfigError("broken catalog")
    monkeypatch.setattr(cli, "load_benchmark_config", bad_config)
    assert asyncio.run(cli.main(cli.parse_args(["--output", str(tmp_path)]))) == 2
    assert not (tmp_path / "results.jsonl").exists()


def test_progress_is_flushed_before_next_case_and_meta_tracks_elapsed(monkeypatch, tmp_path):
    cli = _cli()
    monkeypatch.setattr(cli, "load_benchmark_config", lambda: object())
    monkeypatch.setattr(cli, "iot2_topology", lambda **kwargs: object())
    monkeypatch.setattr(cli, "generate_iot2_cases", lambda *args: [SimpleNamespace(case_id="a"), SimpleNamespace(case_id="b")])
    monkeypatch.setattr(cli, "summarize", lambda records: {})
    class Runner:
        def __init__(self, *args, **kwargs):
            pass
        async def run_case(self, case):
            if case.case_id == "b":
                assert json.loads((tmp_path / "results.jsonl").read_text(encoding="utf-8").strip())["scenario_id"] == "a"
            return [{"scenario_id": case.case_id, "system": "fake", "reason": "kiểm tra"}]
    monkeypatch.setattr(cli, "IotTaskRunner", Runner)
    assert asyncio.run(cli.main(cli.parse_args(["--output", str(tmp_path)]))) == 0
    rows = (tmp_path / "results.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 2
    meta = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["meta"]
    assert meta["cases"] == 2 and meta["elapsed_wall_seconds"] >= 0
    assert len([line for line in (tmp_path / "summary.md").read_text(encoding="utf-8").splitlines() if line.startswith("## ")]) == 8


def test_llm_uses_separate_stratified_runner_and_judge(monkeypatch, tmp_path):
    cli = _cli()
    cases = [SimpleNamespace(case_id="a"), SimpleNamespace(case_id="b")]
    monkeypatch.setattr(cli, "load_benchmark_config", lambda: object())
    monkeypatch.setattr(cli, "iot2_topology", lambda **kwargs: object())
    monkeypatch.setattr(cli, "generate_iot2_cases", lambda *args: cases)
    monkeypatch.setattr(cli, "stratified_sample", lambda rows, count, seed: rows[:1])
    monkeypatch.setattr(cli, "summarize", lambda rows: {})
    monkeypatch.setattr(cli, "LlmReactAgent", lambda model: "llm")
    monkeypatch.setattr(cli, "LlmJudge", lambda model: "judge")
    calls, initializers = [], []
    class Runner:
        def __init__(self, *args, **kwargs):
            self.llm = kwargs["agents"] == ["llm"]
            initializers.append(kwargs)
        async def run_case(self, case):
            calls.append((self.llm, case.case_id))
            return [{"system": "llm" if self.llm else "streaming", "scenario_id": case.case_id}]
    monkeypatch.setattr(cli, "IotTaskRunner", Runner)
    args = cli.parse_args(["--llm-model", "provider/agent", "--judge-model", "provider/judge", "--output", str(tmp_path)])
    assert asyncio.run(cli.main(args)) == 0
    assert calls == [(False, "a"), (True, "a"), (False, "b")]
    assert not initializers[0].get("judge")
    assert initializers[1]["systems"] == () and initializers[1]["judge"] == "judge"
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["meta"]["llm_cases"] == 1


@pytest.mark.parametrize("argv", [["--workers", "0"], ["--workers", "-1"], ["--workers", "bad"],
                                    ["--workers", "2", "--llm-model", "provider/model"]])
def test_workers_configuration_rejected(argv):
    with pytest.raises(SystemExit) as error:
        _cli().parse_args(argv)
    assert error.value.code == 2


def test_workers_default_and_positive_selection():
    assert _cli().parse_args([]).workers == 1
    assert _cli().parse_args(["--workers", "8"]).workers == 8


def test_parallel_path_preserves_order_seed_and_flushes(monkeypatch, tmp_path):
    cli = _cli()
    config, topology = object(), object()
    cases = [SimpleNamespace(case_id="b", seed=71), SimpleNamespace(case_id="a", seed=99)]
    monkeypatch.setattr(cli, "load_benchmark_config", lambda: config)
    monkeypatch.setattr(cli, "iot2_topology", lambda **kw: topology)
    monkeypatch.setattr(cli, "generate_iot2_cases", lambda *args: cases)
    monkeypatch.setattr(cli, "summarize", lambda records: {})
    class Executor:
        def __init__(self, **kwargs):
            assert kwargs["max_workers"] == 2
            assert kwargs["initializer"] is cli._initialize_worker
            assert kwargs["initargs"][:2] == (config, topology)
            assert kwargs["initargs"][3:] == (tuple(cli.STREAMING_SYSTEMS), True)
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def map(self, function, rows):
            assert function is cli._run_worker_case
            assert list(rows) == cases
            yield [{"scenario_id": "b", "seed": 71}]
            assert json.loads((tmp_path / "results.jsonl").read_text(encoding="utf-8"))["seed"] == 71
            yield [{"scenario_id": "a", "seed": 99}]
    monkeypatch.setattr(cli, "ProcessPoolExecutor", Executor)
    assert asyncio.run(cli.main(cli.parse_args(["--workers", "2", "--output", str(tmp_path)]))) == 0
    records = [json.loads(row) for row in (tmp_path / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(r["scenario_id"], r["seed"]) for r in records] == [("b", 71), ("a", 99)]
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["meta"]["workers"] == 2


def test_spawn_pool_matches_serial_small_fixture():
    """Exercise Windows spawn/pickling on a short offline fixture, without provider calls."""
    root = Path(__file__).resolve().parents[3]
    code = '''
import sys
sys.path.insert(0, "scripts")
import asyncio
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from multiprocessing import get_context
import run_iot_task_benchmark as cli
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.benchmarks.iot2_fixtures import quiet_case
if __name__ == "__main__":
    config = replace(cli.load_benchmark_config(), warmup_seconds=5)
    topology = load_topology(default_topology_path(), profile="small")
    cases = [replace(quiet_case(), case_id="z", seed=71), replace(quiet_case(), case_id="a", seed=99)]
    runner = cli.IotTaskRunner(config, topology, run_id="equivalence", systems=("baseline_alertmanager",), agents=[cli.ScriptedTopologyAgent()])
    serial = [asyncio.run(runner.run_case(case)) for case in cases]
    with ProcessPoolExecutor(max_workers=2, mp_context=get_context("spawn"), initializer=cli._initialize_worker,
                             initargs=(config, topology, "equivalence", ("baseline_alertmanager",), True)) as pool:
        parallel = list(pool.map(cli._run_worker_case, cases))
    assert all(row["status"] == "valid" for batch in parallel for row in batch)
    assert parallel == serial
    print("spawn equivalence passed")
'''
    result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True,
                            encoding="utf-8", timeout=90)
    assert result.returncode == 0, result.stderr
    assert "spawn equivalence passed" in result.stdout
