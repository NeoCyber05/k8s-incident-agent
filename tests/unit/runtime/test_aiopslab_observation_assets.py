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
        "trace-gateways.yaml",
    ]
    for filename in required_manifests:
        manifest_path = OBSERVATION_DIR / filename
        assert manifest_path.exists(), f"Missing observation manifest: {filename}"
        content = manifest_path.read_text(encoding="utf-8")
        assert len(content.strip()) > 0
        docs = list(yaml.safe_load_all(content))
        assert len(docs) > 0


def test_jaeger_query_gateways_have_target_specific_nodeports():
    manifest_path = OBSERVATION_DIR / "trace-gateways.yaml"
    assert manifest_path.exists(), "Missing observation manifest: trace-gateways.yaml"

    services = [
        doc
        for doc in yaml.safe_load_all(manifest_path.read_text(encoding="utf-8"))
        if doc is not None
    ]
    assert len(services) == 2

    expected = [
        ("test-hotel-reservation", {"io.kompose.service": "jaeger"}, 32003),
        ("test-social-network", {"service": "jaeger"}, 32004),
    ]
    for service, (namespace, selector, node_port) in zip(services, expected, strict=True):
        assert service["apiVersion"] == "v1"
        assert service["kind"] == "Service"
        assert service["metadata"]["name"] == "jaeger-query-gateway"
        assert service["metadata"]["namespace"] == namespace
        assert service["spec"]["type"] == "NodePort"
        assert service["spec"]["selector"] == selector
        assert service["spec"]["ports"] == [
            {
                "name": "query-http",
                "port": 16686,
                "targetPort": 16686,
                "nodePort": node_port,
            }
        ]


def test_only_trace_gateway_manifest_is_reincluded_from_aiopslab_ignore_rule():
    expected_ignored = [
        ("infra/aiopslab/observation/trace-gateways.yaml", False),
        ("infra/aiopslab/observation/loki.yaml", True),
        ("infra/aiopslab/other/placeholder.yaml", True),
    ]
    for path, should_be_ignored in expected_ignored:
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", "--quiet", "--", path],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode in (0, 1), result.stderr
        assert (result.returncode == 0) is should_be_ignored, path


def _run_observation_installer(tmp_path: Path, missing_namespace: str | None = None):
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("PowerShell is required to exercise the observation installer")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    command_log = tmp_path / "kubectl.log"
    kubectl_stub = """@echo off
if defined FAKE_KUBECTL_LOG echo %*>>"%FAKE_KUBECTL_LOG%"
if "%1"=="get" if "%2"=="service" (
  if defined FAKE_MISSING_NODEPORT if "%5"=="%FAKE_MISSING_NODEPORT%" exit /b 0
  if "%5"=="test-hotel-reservation" echo 32003
  if "%5"=="test-social-network" echo 32004
)
exit /b 0
"""
    (fake_bin / "kubectl.cmd").write_text(kubectl_stub, encoding="ascii")

    env = os.environ.copy()
    env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
    env["FAKE_KUBECTL_LOG"] = str(command_log)
    if missing_namespace is not None:
        env["FAKE_MISSING_NODEPORT"] = missing_namespace
    else:
        env.pop("FAKE_MISSING_NODEPORT", None)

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


def test_observation_installer_applies_and_verifies_jaeger_gateways(tmp_path: Path):
    result, kubectl_log = _run_observation_installer(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "trace-gateways.yaml" in kubectl_log
    assert "32003" in result.stdout
    assert "32004" in result.stdout


@pytest.mark.parametrize("namespace", ["test-hotel-reservation", "test-social-network"])
def test_observation_installer_fails_when_a_jaeger_nodeport_is_missing(
    tmp_path: Path, namespace: str
):
    result, _ = _run_observation_installer(tmp_path, missing_namespace=namespace)

    assert result.returncode != 0
    assert namespace in (result.stdout + result.stderr)
