from __future__ import annotations

import json
from pathlib import Path
import pytest

from scripts.audit_mongo_cutover import audit_python_tree, audit_repo_cutover, main


def test_sql_import_is_found_but_comment_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "active.py").write_text("from sqlalchemy import select\n", encoding="utf-8")
    (tmp_path / "notes.py").write_text("# sqlalchemy was removed\n", encoding="utf-8")
    report = audit_python_tree(tmp_path)
    assert [item["path"] for item in report["sql_imports"]] == ["active.py"]


def test_alias_and_dynamic_import_detected(tmp_path: Path) -> None:
    code = (
        "import sqlalchemy as sa\n"
        "import importlib\n"
        "mod = importlib.import_module('sqlalchemy.orm')\n"
    )
    (tmp_path / "dynamic.py").write_text(code, encoding="utf-8")
    report = audit_python_tree(tmp_path)
    paths = [item["path"] for item in report["sql_imports"]]
    assert "dynamic.py" in paths
    modules = [item["module"] for item in report["sql_imports"] if item["path"] == "dynamic.py"]
    assert any("sqlalchemy" in m for m in modules)


def test_table_declaration_detected_without_importing_model(tmp_path: Path) -> None:
    code = (
        "class IncidentModel:\n"
        "    __tablename__ = 'incident_cases'\n"
    )
    (tmp_path / "models.py").write_text(code, encoding="utf-8")
    report = audit_python_tree(tmp_path)
    tables = [item["table"] for item in report["table_declarations"]]
    assert "incident_cases" in tables


def test_config_and_docker_references(tmp_path: Path) -> None:
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  api:\n    environment:\n      DATABASE_URL: postgresql+asyncpg://...\n",
        encoding="utf-8",
    )
    (tmp_path / "clean.yml").write_text(
        "services:\n  api:\n    environment:\n      MONGODB_URI: mongodb://...\n",
        encoding="utf-8",
    )
    report = audit_repo_cutover(tmp_path)
    config_matches = [item["path"] for item in report["config_sql_references"]]
    assert "docker-compose.yml" in config_matches
    assert "clean.yml" not in config_matches


def test_cli_json_and_assert_flag(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    (tmp_path / "bad.py").write_text("import sqlalchemy\n", encoding="utf-8")
    out_file = tmp_path / "audit.json"
    ret = main(["--root", str(tmp_path), "--json", str(out_file), "--assert-mongo-only"])
    assert ret == 1
    assert out_file.exists()
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert len(data["sql_imports"]) > 0

    # Test clean directory passes with --assert-mongo-only
    clean_dir = tmp_path / "clean_dir"
    clean_dir.mkdir()
    (clean_dir / "good.py").write_text("import pymongo\n", encoding="utf-8")
    clean_out = tmp_path / "clean.json"
    ret_clean = main(["--root", str(clean_dir), "--json", str(clean_out), "--assert-mongo-only"])
    assert ret_clean == 0
