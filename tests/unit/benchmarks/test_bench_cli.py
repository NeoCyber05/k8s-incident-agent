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


def test_offline_smoke_writes_report(cli, tmp_path, capsys):
    code = cli.main(["--fleet-profile", "small", "--suite", "smoke", "--scenarios", "power_fail", "camera_fail", "--output-dir", str(tmp_path)])
    assert code == 0
    (out,) = list(tmp_path.glob("its-*"))
    data = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert data["metadata"]["mode"] == "offline" and data["metadata"]["suite"] == "smoke"
    assert data['metadata']['fleet']['profile'] == 'small'
    assert data['metadata']['fleet']['devices'] == 94
    assert 'Fleet: `small`' in (out / 'summary.md').read_text(encoding='utf-8')
    assert {run["case"]["case_id"] for run in data["runs"]} == {"power_fail", "camera_fail"}
    assert (out / "summary.md").is_file()
    assert "aiops_its" in capsys.readouterr().out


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


def test_full_suite_metadata_distinguishes_demo_and_lab(cli, tmp_path, monkeypatch):
    async def skip_execution(*args):
        return []
    monkeypatch.setattr(cli, 'run_modes', skip_execution)
    assert cli.main(['--fleet-profile','small','--suite','full','--output-dir',str(tmp_path)]) == 0
    (out,) = list(tmp_path.glob('its-*'))
    scopes = json.loads((out / 'results.json').read_text(encoding='utf-8'))['metadata']['fleet_by_scope']
    assert scopes['demo']['devices'] == 94
    assert scopes['hardware_lab']['devices'] == 3
