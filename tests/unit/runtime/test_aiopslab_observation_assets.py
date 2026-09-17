from pathlib import Path
import yaml
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
KIND_CONFIG = REPO_ROOT / "AIOpsLab" / "kind" / "kind-config-windows.yaml"
OBSERVATION_DIR = REPO_ROOT / "infra" / "aiopslab" / "observation"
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
