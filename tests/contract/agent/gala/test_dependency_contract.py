from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[4]


def _deps(path: Path) -> dict[str, str]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    values = data["project"]["dependencies"]
    return {value.split("=", 1)[0].split(">", 1)[0].lower(): value for value in values}


def test_backend_dependency_manifests_pin_same_baro_release() -> None:
    root = _deps(ROOT / "pyproject.toml")
    backend = _deps(ROOT / "src/backend/pyproject.toml")
    assert root["fse-baro"] == "fse-baro==0.2.2"
    assert backend["fse-baro"] == root["fse-baro"]
    for name in ("numpy", "scipy", "pandas", "networkx", "scikit-learn"):
        assert backend[name] == root[name]


def test_backend_image_uses_frozen_root_lock() -> None:
    dockerfile = (ROOT / "infra/local/Dockerfile.backend").read_text(encoding="utf-8")
    assert "COPY pyproject.toml uv.lock" in dockerfile
    assert "uv sync --frozen --no-dev --no-install-project" in dockerfile
    assert "pip install --no-cache-dir" not in dockerfile


def test_baro_imports_from_installed_package_not_repo_reference() -> None:
    import sys
    # Temporarily remove repo_reference from sys.path if present
    repo_ref_paths = [p for p in sys.path if "repo_reference" in p]
    for p in repo_ref_paths:
        sys.path.remove(p)

    try:
        from baro.anomaly_detection import bocpd
        from baro.root_cause_analysis import robust_scorer
        import baro
        origin = getattr(baro, "__file__", "")
        assert "repo_reference" not in origin
        assert callable(bocpd)
        assert callable(robust_scorer)
    finally:
        for p in repo_ref_paths:
            sys.path.append(p)

