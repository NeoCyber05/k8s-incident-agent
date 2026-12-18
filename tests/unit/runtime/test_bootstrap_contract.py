from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
BOOTSTRAP_SCRIPT = REPO_ROOT / "scripts" / "bootstrap-aiopslab-kind.ps1"
START_SCRIPT = REPO_ROOT / "scripts" / "start-k8s-incident-agent.ps1"
VERIFY_FLEET_SCRIPT = REPO_ROOT / "scripts" / "verify-aiopslab-fleet.ps1"
INSTALL_OBS_SCRIPT = REPO_ROOT / "scripts" / "install-aiopslab-observation.ps1"


def test_bootstrap_does_not_unconditionally_delete_cluster():
    assert BOOTSTRAP_SCRIPT.exists()
    content = BOOTSTRAP_SCRIPT.read_text(encoding="utf-8")
    assert "kind delete cluster" not in content or "confirm" in content.lower() or "exit 2" in content.lower()
    # Ensure it defines or checks for all 5 ports
    for port in ("32000", "32001", "32002", "32010", "32011"):
        assert port in content, f"Port {port} not referenced in bootstrap script"
    # Ensure KIND_RECREATE_REQUIRED code 2 exists
    assert "KIND_RECREATE_REQUIRED" in content
    assert "exit 2" in content


def test_bootstrap_redacts_sensitive_values():
    content = BOOTSTRAP_SCRIPT.read_text(encoding="utf-8")
    assert "client-certificate-data" not in content
    assert "client-key-data" not in content
    assert "password" not in content.lower() or "redact" in content.lower() or "password" not in content


def test_start_and_verify_scripts_exist_and_contract():
    assert START_SCRIPT.exists()
    assert VERIFY_FLEET_SCRIPT.exists()
    assert INSTALL_OBS_SCRIPT.exists()

    start_content = START_SCRIPT.read_text(encoding="utf-8")
    assert "bootstrap-aiopslab-kind.ps1" in start_content
    assert "install-aiopslab-observation.ps1" in start_content
    assert "compose.yaml" in start_content

    verify_content = VERIFY_FLEET_SCRIPT.read_text(encoding="utf-8")
    for port in ("32000", "32001", "32002", "32010", "32011"):
        assert port in verify_content
    assert "1818" in verify_content
    assert "hotel-reservation" in verify_content
    assert "social-network" in verify_content
