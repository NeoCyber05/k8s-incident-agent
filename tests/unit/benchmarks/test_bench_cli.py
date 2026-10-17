import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "run_its_benchmark.py"


@pytest.fixture(scope="module")
def cli():
    spec = importlib.util.spec_from_file_location("run_its_benchmark", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_mode_and_suite_must_agree(cli, tmp_path):
    assert cli.main(["--fleet-profile", "small", "--mode", "hardware", "--suite", "named", "--output-dir", str(tmp_path)]) == 2
    assert cli.main(["--fleet-profile", "small", "--suite", "named", "--scenarios", "nope", "--output-dir", str(tmp_path)]) == 2
    assert not list(tmp_path.glob("its-*"))


def test_live_precondition_failure_exits_2(cli, tmp_path):
    code = cli.main(
        ["--fleet-profile", "small", "--mode", "live", "--suite", "smoke", "--simulator-url", "http://127.0.0.1:9", "--output-dir", str(tmp_path)]
    )
    assert code == 2 and not list(tmp_path.glob("its-*"))


def test_hardware_dry_run_prints_plan(cli, tmp_path, capsys):
    code = cli.main(["--mode", "hardware", "--hardware-cases", "grid_loss", "--dry-run", "--output-dir", str(tmp_path)])
    assert code == 0
    assert "Rút adapter" in capsys.readouterr().out
    (out,) = list(tmp_path.glob('its-*'))
    data = json.loads((out / 'results.json').read_text(encoding='utf-8'))
    lab = cli.lab_twin_topology(cli.load_benchmark_config())
    assert data['metadata']['fleet']['devices'] == len(lab.devices())
    assert data['metadata']['fleet']['sites'] == len(lab.nodes('site'))
    assert data['metadata']['fleet']['profile'] == 'hardware_lab'
    assert set(data['metadata']['fleet_by_scope']) == {'hardware_lab'}


def test_default_run_is_live_named_on_demo_fleet(cli, tmp_path, monkeypatch):
    async def skip_execution(*args):
        return []
    monkeypatch.setattr(cli, 'run_modes', skip_execution)
    assert cli.main(['--fleet-profile','small','--output-dir',str(tmp_path)]) == 0
    (out,) = list(tmp_path.glob('its-*'))
    metadata = json.loads((out / 'results.json').read_text(encoding='utf-8'))['metadata']
    assert metadata['mode'] == 'live' and metadata['suite'] == 'named'
    assert set(metadata['fleet_by_scope']) == {'demo'}
    assert metadata['fleet']['devices'] == 94
