"""Audit script for MongoDB Fast Cutover.

Performs AST-based Python code scanning and configuration inspection
to inventory SQL dependencies, table declarations, and connection strings
without importing product modules or scanning secrets.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

SQL_MODULE_PREFIXES = ("sqlalchemy", "asyncpg", "alembic", "psycopg", "sqlmodel")
IGNORE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "AIOpsLab",  # Third-party benchmark repo
    ".agents",
    ".claude",
    ".codegraph",
    ".uv-cache",
    ".uv-cache-chat",
    "tmp",
    "repo_reference",
    "metrics_output",
    "trace_output",
}


class SqlImportVisitor(ast.NodeVisitor):
    def __init__(self, rel_path: str) -> None:
        self.rel_path = rel_path
        self.sql_imports: list[dict[str, str]] = []
        self.table_declarations: list[dict[str, str]] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.name
            if any(name == p or name.startswith(p + ".") for p in SQL_MODULE_PREFIXES):
                self.sql_imports.append({
                    "path": self.rel_path,
                    "line": str(node.lineno),
                    "module": name,
                    "alias": alias.asname or name,
                })
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            name = node.module
            if any(name == p or name.startswith(p + ".") for p in SQL_MODULE_PREFIXES):
                self.sql_imports.append({
                    "path": self.rel_path,
                    "line": str(node.lineno),
                    "module": name,
                    "alias": ", ".join(a.name for a in node.names),
                })
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        # Detect dynamic imports like importlib.import_module("sqlalchemy...")
        is_import_call = False
        if isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
            is_import_call = True
        elif isinstance(node.func, ast.Name) and node.func.id == "__import__":
            is_import_call = True

        if is_import_call and node.args:
            first_arg = node.args[0]
            if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                arg_val = first_arg.value
                if any(arg_val == p or arg_val.startswith(p + ".") for p in SQL_MODULE_PREFIXES):
                    self.sql_imports.append({
                        "path": self.rel_path,
                        "line": str(node.lineno),
                        "module": arg_val,
                        "alias": "dynamic",
                    })
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for item in node.body:
            # Check __tablename__ = "..."
            if isinstance(item, ast.Assign):
                for target in item.targets:
                    if isinstance(target, ast.Name) and target.id == "__tablename__":
                        if isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                            self.table_declarations.append({
                                "path": self.rel_path,
                                "line": str(item.lineno),
                                "class": node.name,
                                "table": item.value.value,
                            })
        self.generic_visit(node)


def audit_python_tree(root: Path) -> dict[str, list[dict[str, str]]]:
    """Scan Python files under root using AST for SQL imports and table declarations."""
    sql_imports: list[dict[str, str]] = []
    table_declarations: list[dict[str, str]] = []

    for dirpath, dirnames, filenames in os.walk(root):
        # Filter directories in-place to avoid descending into ignored directories
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]

        for fname in filenames:
            if not fname.endswith(".py"):
                continue
            full_path = Path(dirpath) / fname
            try:
                rel_path = str(full_path.relative_to(root)).replace("\\", "/")
            except ValueError:
                rel_path = str(full_path).replace("\\", "/")

            try:
                content = full_path.read_text(encoding="utf-8")
                tree = ast.parse(content, filename=str(full_path))
                visitor = SqlImportVisitor(rel_path)
                visitor.visit(tree)
                sql_imports.extend(visitor.sql_imports)
                table_declarations.extend(visitor.table_declarations)
            except (SyntaxError, UnicodeDecodeError):
                continue

    return {
        "sql_imports": sql_imports,
        "table_declarations": table_declarations,
    }


def audit_repo_cutover(root: Path) -> dict[str, Any]:
    """Perform full cutover audit: Python AST + config/compose/Dockerfile/Makefile."""
    product_dir = root / "src" / "backend" / "aiops_its"
    python_target = product_dir if product_dir.exists() else root
    python_report = audit_python_tree(python_target)

    config_sql_references: list[dict[str, str]] = []
    sql_patterns = re.compile(r"(DATABASE_URL|postgresql\+asyncpg|postgresql://|alembic upgrade)", re.IGNORECASE)

    scanned_exts = {".yml", ".yaml", ".env", ".example", ".sh", ".ps1", ".toml"}
    scanned_names = {"Makefile", "Dockerfile"}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]

        for fname in filenames:
            full_path = Path(dirpath) / fname
            is_target = (
                fname in scanned_names
                or any(fname.endswith(ext) for ext in scanned_exts)
                or fname.startswith("Dockerfile")
            )
            if not is_target:
                continue

            try:
                rel_path = str(full_path.relative_to(root)).replace("\\", "/")
            except ValueError:
                rel_path = str(full_path).replace("\\", "/")

            # Skip audit script itself and docs
            if rel_path.startswith("docs/") or "audit_mongo_cutover" in rel_path:
                continue

            try:
                content = full_path.read_text(encoding="utf-8", errors="ignore")
                for lineno, line in enumerate(content.splitlines(), start=1):
                    if sql_patterns.search(line):
                        config_sql_references.append({
                            "path": rel_path,
                            "line": str(lineno),
                            "content": line.strip()[:100],
                        })
            except Exception:
                continue

    return {
        "sql_imports": python_report["sql_imports"],
        "table_declarations": python_report["table_declarations"],
        "config_sql_references": config_sql_references,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MongoDB Fast Cutover Dependency Audit")
    parser.add_argument("--root", type=str, default=".", help="Root directory to audit")
    parser.add_argument("--json", type=str, dest="json_out", default=None, help="Output JSON path")
    parser.add_argument(
        "--assert-mongo-only",
        action="store_true",
        help="Exit with 1 if any SQL import or config reference remains",
    )
    args = parser.parse_args(argv)

    root_path = Path(args.root).resolve()
    report = audit_repo_cutover(root_path)

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Audit report written to {out_path}")

    sql_import_count = len(report["sql_imports"])
    table_decl_count = len(report["table_declarations"])
    config_ref_count = len(report["config_sql_references"])

    print(f"Audit summary: {sql_import_count} SQL imports, {table_decl_count} table declarations, {config_ref_count} config SQL refs")

    if args.assert_mongo_only and (sql_import_count > 0 or config_ref_count > 0):
        print(f"ASSERTION FAILED: Found {sql_import_count} SQL imports and {config_ref_count} config SQL references.")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
