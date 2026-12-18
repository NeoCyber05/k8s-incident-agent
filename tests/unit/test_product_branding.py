"""Branding and nomenclature purity tests for K8s Incident Agent."""

from pathlib import Path
import re
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_SRC = REPO_ROOT / "src" / "backend" / "k8s_incident_agent"
FRONTEND_SRC = REPO_ROOT / "src" / "web" / "src"

EXCLUDED_PARTS = {
    "agent/benchmark",
    "benchmark",
    "migrations",
    "node_modules",
    "dist",
    ".venv",
}


def is_excluded(path: Path) -> bool:
    rel = path.relative_to(REPO_ROOT).as_posix()
    return any(ex in rel for ex in EXCLUDED_PARTS)


def test_no_vietops_in_active_backend_code():
    """Active backend code (outside protected benchmark dirty files) must use K8s Incident Agent."""
    violations = []
    for py_file in BACKEND_SRC.rglob("*.py"):
        if is_excluded(py_file):
            continue
        content = py_file.read_text(encoding="utf-8")
        if "VietOps" in content:
            violations.append(str(py_file.relative_to(REPO_ROOT)))

    assert not violations, f"Found 'VietOps' in active backend files: {violations}"


def test_no_vietops_in_frontend_source():
    """Frontend source code must not mention VietOps."""
    violations = []
    for ext in ("*.ts", "*.tsx", "*.css", "*.html"):
        for fe_file in FRONTEND_SRC.rglob(ext):
            if is_excluded(fe_file):
                continue
            content = fe_file.read_text(encoding="utf-8")
            if "VietOps" in content:
                violations.append(str(fe_file.relative_to(REPO_ROOT)))

    assert not violations, f"Found 'VietOps' in frontend files: {violations}"


def test_target_components_forbid_environment_labels():
    """Target components and models must not expose forbidden environment classification labels."""
    target_files = [
        BACKEND_SRC / "targets" / "models.py",
        FRONTEND_SRC / "features" / "targets" / "TargetListPage.tsx",
    ]

    forbidden_pattern = re.compile(r"\b(Production|Sandbox|Simulation|Fixture)\b", re.IGNORECASE)

    for file_path in target_files:
        assert file_path.exists(), f"Expected file {file_path} to exist"
        content = file_path.read_text(encoding="utf-8")
        matches = forbidden_pattern.findall(content)
        assert not matches, f"Forbidden environment labels {matches} found in {file_path.name}"
