from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
ACCEPTANCE_SCRIPT = REPO_ROOT / "scripts" / "accept-aiopslab.ps1"
ACCEPTANCE_MODULE = REPO_ROOT / "scripts" / "lib" / "AIOpsLabAcceptance.psm1"
GITIGNORE = REPO_ROOT / ".gitignore"


def test_acceptance_script_has_no_direct_alert_injection():
    assert ACCEPTANCE_SCRIPT.exists(), f"{ACCEPTANCE_SCRIPT} must exist"
    text = ACCEPTANCE_SCRIPT.read_text(encoding="utf-8")
    assert "/api/v1/webhooks/alertmanager" not in text, (
        "Script must not directly call Alertmanager webhook - alert must be fired naturally."
    )
    assert "simulate-benchmark" not in text, "Script must not use simulated benchmark shortcut."
    assert "Request-ScenarioRecovery" in text, "Script must call Request-ScenarioRecovery."
    assert "finally" in text, "Script must include a finally block to guarantee recovery."


def test_acceptance_module_exports_required_helpers():
    assert ACCEPTANCE_MODULE.exists(), f"{ACCEPTANCE_MODULE} must exist"
    text = ACCEPTANCE_MODULE.read_text(encoding="utf-8")
    required_functions = [
        "Initialize-AIOpsLabAcceptanceContext",
        "Assert-ObservationPlaneReady",
        "Invoke-ScenarioMutation",
        "Request-ScenarioRecovery",
        "Export-EvidenceBundle",
        "Redact-SensitiveData",
        "Wait-ForTargetState",
        "Wait-ForAlertStatus",
    ]
    for fn in required_functions:
        assert fn in text, f"Module {ACCEPTANCE_MODULE.name} must define function {fn}"


def test_artifact_path_is_ignored():
    assert GITIGNORE.exists(), ".gitignore must exist"
    content = GITIGNORE.read_text(encoding="utf-8")
    assert ".artifacts/aiopslab/" in content, ".gitignore must ignore .artifacts/aiopslab/"
