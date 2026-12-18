from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
INCIDENT_ROOT = ROOT / "src" / "backend" / "k8s_incident_agent" / "agent" / "incident"
BENCHMARK_ROOT = ROOT / "src" / "backend" / "k8s_incident_agent" / "agent" / "benchmark"


def test_incident_package_does_not_import_benchmark_runtime():
    incident_sources = "\n".join(
        path.read_text(encoding="utf-8")
        for path in INCIDENT_ROOT.rglob("*.py")
    )
    assert "k8s_incident_agent.agent.benchmark" not in incident_sources


def test_benchmark_runtime_isolated_in_its_own_folder():
    assert BENCHMARK_ROOT.is_dir()
    assert (BENCHMARK_ROOT / "adapter.py").is_file()
    assert (BENCHMARK_ROOT / "protocol.py").is_file()
    assert (BENCHMARK_ROOT / "graph.py").is_file()
