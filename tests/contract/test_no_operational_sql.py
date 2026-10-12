"""Contract test asserting zero operational SQL imports in product codebase."""

from __future__ import annotations

from pathlib import Path
import sys

# Ensure repository root is on sys.path for scripts import
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.audit_mongo_cutover import audit_python_tree


def test_product_code_has_no_direct_operational_sql_imports() -> None:
    """Verify that no operational Python file in src/backend/aiops_its imports SQL libraries."""
    backend_root = REPO_ROOT / "src" / "backend" / "aiops_its"
    report = audit_python_tree(backend_root)
    assert report["sql_imports"] == [], (
        f"Found {len(report['sql_imports'])} SQL imports in product code:\n"
        + "\n".join(f"  {item['path']}:{item['line']} -> {item['module']}" for item in report["sql_imports"][:20])
        + (f"\n  ...and {len(report['sql_imports']) - 20} more" if len(report['sql_imports']) > 20 else "")
    )


def test_product_code_has_no_sql_table_declarations() -> None:
    """Verify that no SQLAlchemy __tablename__ declarations remain in product code."""
    backend_root = REPO_ROOT / "src" / "backend" / "aiops_its"
    report = audit_python_tree(backend_root)
    assert report["table_declarations"] == [], (
        f"Found {len(report['table_declarations'])} table declarations in product code:\n"
        + "\n".join(f"  {item['path']}:{item['line']} -> {item['class']} ({item['table']})" for item in report["table_declarations"][:20])
    )
