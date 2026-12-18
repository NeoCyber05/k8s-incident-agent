"""Contract test asserting zero operational SQL imports in product codebase."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_SQL_MODULES = frozenset({"sqlalchemy", "alembic", "asyncpg", "psycopg", "sqlite3", "sqlmodel"})


def _audit_python_tree(root: Path) -> dict[str, list[dict[str, object]]]:
    sql_imports: list[dict[str, object]] = []
    table_declarations: list[dict[str, object]] = []

    for py_file in sorted(root.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    if top in FORBIDDEN_SQL_MODULES:
                        sql_imports.append({"path": str(py_file), "line": node.lineno, "module": alias.name})
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                if top in FORBIDDEN_SQL_MODULES:
                    sql_imports.append({"path": str(py_file), "line": node.lineno, "module": node.module})
            elif isinstance(node, ast.ClassDef):
                for stmt in node.body:
                    if isinstance(stmt, ast.Assign):
                        for target in stmt.targets:
                            if isinstance(target, ast.Name) and target.id == "__tablename__":
                                table = ast.literal_eval(stmt.value) if isinstance(stmt.value, ast.Constant) else "?"
                                table_declarations.append({"path": str(py_file), "line": stmt.lineno, "class": node.name, "table": table})

    return {"sql_imports": sql_imports, "table_declarations": table_declarations}


def test_product_code_has_no_direct_operational_sql_imports() -> None:
    """Verify that no operational Python file in src/backend/k8s_incident_agent imports SQL libraries."""
    backend_root = REPO_ROOT / "src" / "backend" / "k8s_incident_agent"
    report = _audit_python_tree(backend_root)
    assert report["sql_imports"] == [], (
        f"Found {len(report['sql_imports'])} SQL imports in product code:\n"
        + "\n".join(f"  {item['path']}:{item['line']} -> {item['module']}" for item in report["sql_imports"][:20])
        + (f"\n  ...and {len(report['sql_imports']) - 20} more" if len(report['sql_imports']) > 20 else "")
    )


def test_product_code_has_no_sql_table_declarations() -> None:
    """Verify that no SQLAlchemy __tablename__ declarations remain in product code."""
    backend_root = REPO_ROOT / "src" / "backend" / "k8s_incident_agent"
    report = _audit_python_tree(backend_root)
    assert report["table_declarations"] == [], (
        f"Found {len(report['table_declarations'])} table declarations in product code:\n"
        + "\n".join(f"  {item['path']}:{item['line']} -> {item['class']} ({item['table']})" for item in report["table_declarations"][:20])
    )
