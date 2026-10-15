from pathlib import Path
import os
import shutil
import subprocess

import yaml
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
KIND_CONFIG = REPO_ROOT / "AIOpsLab" / "kind" / "kind-config-windows.yaml"
OBSERVATION_DIR = REPO_ROOT / "infra" / "aiopslab" / "observation"
OBSERVATION_INSTALLER = REPO_ROOT / "scripts" / "install-aiopslab-observation.ps1"
RECORDING_RULES = REPO_ROOT / "config" / "prometheus" / "recording_rules" / "aiopslab.yaml"
ALERT_RULES = REPO_ROOT / "config" / "prometheus" / "alert_rules" / "aiopslab.yaml"


def test_kind_gateway_ports_are_unique_and_complete():
    assert KIND_CONFIG.exists()
    config = yaml.safe_load(KIND_CONFIG.read_text(encoding="utf-8"))
    mappings = config["nodes"][0]["extraPortMappings"]
    ports = [item["hostPort"] for item in mappings]
    assert len(ports) == len(set(ports)), "Host ports must be unique"
    assert set(ports) == {32000, 32001, 32002, 32010, 32011}
    for m in mappings:
        assert m["containerPort"] == m["hostPort"]
        assert m["protocol"].upper() == "TCP"


def test_aiopslab_rules_have_bounded_identity_labels():
    for rule_file in (RECORDING_RULES, ALERT_RULES):
        assert rule_file.exists()
        doc = yaml.safe_load(rule_file.read_text(encoding="utf-8"))
        groups = doc.get("groups", [])
        assert len(groups) > 0
        for group in groups:
            for rule in group.get("rules", []):
                labels = rule.get("labels", {})
                assert "application" in labels, f"Missing 'application' label in {rule}"
                assert "namespace" in labels, f"Missing 'namespace' label in {rule}"
                assert "lab_run_id" not in labels, f"Forbidden 'lab_run_id' label in {rule}"


def test_observation_plane_manifests_exist_and_are_valid():
    required_manifests = [
        "prometheus-values.yaml",
        "alertmanager-values.yaml",
        "loki.yaml",
        "alloy.yaml",
        "istio-telemetry.yaml",
        "gateway-services.yaml",
    ]
    for filename in required_manifests:
        manifest_path = OBSERVATION_DIR / filename
        assert manifest_path.exists(), f"Missing observation manifest: {filename}"
        content = manifest_path.read_text(encoding="utf-8")
        assert len(content.strip()) > 0
        docs = list(yaml.safe_load_all(content))
        assert len(docs) > 0


def test_tempo_collector_assets_are_reincluded_from_aiopslab_ignore_rule():
    for path, ignored in [
        ("infra/aiopslab/observation/tempo/base/collector.yaml", False),
        ("infra/aiopslab/observation/loki.yaml", True),
        ("infra/aiopslab/other/placeholder.yaml", True),
    ]:
        result = subprocess.run(["git", "check-ignore", "--no-index", "--quiet", "--", path], cwd=REPO_ROOT)
        assert (result.returncode == 0) is ignored


def _run_observation_installer(tmp_path: Path, missing_namespace: str | None = None):
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("PowerShell is required to exercise the observation installer")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    command_log = tmp_path / "kubectl.log"
    kubectl_stub = """@echo off
if defined FAKE_KUBECTL_LOG echo %*>>"%FAKE_KUBECTL_LOG%"
if "%1"=="rollout" (
  if defined FAKE_MISSING_COLLECTOR if "%5"=="%FAKE_MISSING_COLLECTOR%" exit /b 1
)
exit /b 0
"""
    (fake_bin / "kubectl.cmd").write_text(kubectl_stub, encoding="ascii")
    (fake_bin / "helm.cmd").write_text("@echo off\nexit /b 0\n", encoding="ascii")

    env = os.environ.copy()
    env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
    env["FAKE_KUBECTL_LOG"] = str(command_log)
    if missing_namespace is not None:
        env["FAKE_MISSING_COLLECTOR"] = missing_namespace
    else:
        env.pop("FAKE_MISSING_COLLECTOR", None)

    result = subprocess.run(
        [powershell, "-NoProfile", "-File", str(OBSERVATION_INSTALLER)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    log = command_log.read_text(encoding="utf-8") if command_log.exists() else ""
    return result, log


def test_observation_installer_applies_and_verifies_tempo_collectors(tmp_path: Path):
    result, kubectl_log = _run_observation_installer(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "apply -k" in kubectl_log
    assert "delete deployment jaeger" in kubectl_log
    assert "Verified Tempo collector" in result.stdout
    assert "test-social-network" in result.stdout


@pytest.mark.parametrize("namespace", ["test-hotel-reservation", "test-social-network"])
def test_observation_installer_fails_when_a_tempo_collector_is_unready(
    tmp_path: Path, namespace: str
):
    result, _ = _run_observation_installer(tmp_path, missing_namespace=namespace)

    assert result.returncode != 0
    assert namespace in (result.stdout + result.stderr)
