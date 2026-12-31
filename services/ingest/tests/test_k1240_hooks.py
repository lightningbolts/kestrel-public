"""Tests for K-1240: open-core ingest plugin hooks and workspace boundary."""

from __future__ import annotations

import ast
import importlib.metadata
import importlib.util
import pathlib
import re
from datetime import date
from typing import Any

import pytest
from kestrel_ingest import hooks
from kestrel_ingest.acceptance import wa as wa_acceptance
from kestrel_ingest.adapters.ut_legislature import live as ut_live
from kestrel_ingest.benchmark import collect as bench_collect
from kestrel_ingest.pipeline import commit

try:
    from kestrel_ingest.workspace_hooks import WorkspaceHooks
except ModuleNotFoundError:
    WorkspaceHooks = None  # type: ignore[assignment,misc]

INGEST_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "kestrel_ingest"
PRIVATE_DIRS = frozenset({"alerts", "insights", "reports"})
PRIVATE_FILES = frozenset(
    {
        "bot_retention.py",
        "chat_retention.py",
        "positions.py",
        "workspace_hooks.py",
    }
)
PRIVATE_MODULES = PRIVATE_DIRS | {f.removesuffix(".py") for f in PRIVATE_FILES}
APP_SCHEMA_RE = re.compile(r"\bapp\.[a-z_][a-z0-9_]*")
IGNORED_APP_TOKENS = frozenset({"app.leg", "app.tn"})


class _BoomCursor:
    """Fails if open-core DefaultHooks accidentally executes SQL."""

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"DefaultHooks should not execute SQL: {args}")


class _BoomConn:
    def cursor(self) -> _BoomCursor:
        return _BoomCursor()


def test_default_hooks_open_core_no_ops() -> None:
    with hooks.use_hooks(hooks.DefaultHooks()):
        assert not commit.version_has_drafts(_BoomCursor(), "00000000-0000-0000-0000-000000000000")
        assert ut_live.watched_reader("postgresql://unused")("2026GS") == []
        assert wa_acceptance.deliveries_on(_BoomConn(), date(2026, 2, 1)) == ([], [])
        sql = bench_collect.collect_sql()
        assert "app.deliveries" not in sql
        assert "where false" in sql


def test_workspace_hooks_discovered_when_present() -> None:
    hooks.set_hooks(None)
    try:
        active = hooks.get_hooks()
        if WorkspaceHooks is None:
            pytest.skip("open-core mode")
        assert isinstance(active, WorkspaceHooks)
        assert "app.deliveries" in bench_collect.collect_sql()
    finally:
        hooks.set_hooks(None)


def test_discovery_falls_back_to_default_hooks_without_workspace_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda *, group: ())
    real_find_spec = importlib.util.find_spec

    def _hide_workspace(name: str, package: str | None = None) -> Any:
        if name == "kestrel_ingest.workspace_hooks":
            return None
        return real_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", _hide_workspace)
    hooks.set_hooks(None)
    try:
        assert isinstance(hooks.get_hooks(), hooks.DefaultHooks)
    finally:
        hooks.set_hooks(None)


def test_discovery_prefers_entry_point_over_workspace_hooks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = hooks.DefaultHooks()

    class _FakeEP:
        def load(self) -> Any:
            return lambda: sentinel

    monkeypatch.setattr(importlib.metadata, "entry_points", lambda *, group: (_FakeEP(),))
    hooks.set_hooks(None)
    try:
        assert hooks.get_hooks() is sentinel
    finally:
        hooks.set_hooks(None)


def _iter_open_core_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in sorted(INGEST_SRC.rglob("*.py")):
        rel = path.relative_to(INGEST_SRC)
        if rel.parts[0] in PRIVATE_DIRS or str(rel) in PRIVATE_FILES:
            continue
        files.append(path)
    return files


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                ids.add(id(node.body[0].value))
    return ids


def test_open_core_ingest_has_no_workspace_imports_or_app_sql() -> None:
    import_violations: list[str] = []
    sql_violations: list[str] = []

    for path in _iter_open_core_files():
        rel = str(path.relative_to(INGEST_SRC))
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
        docs = _docstring_nodes(tree)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if (
                        len(parts) >= 2
                        and parts[0] == "kestrel_ingest"
                        and parts[1] in PRIVATE_MODULES
                    ):
                        import_violations.append(f"{rel}:{node.lineno} imports {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                parts = mod.split(".") if mod else []
                if parts and parts[0] == "kestrel_ingest":
                    if len(parts) >= 2 and parts[1] in PRIVATE_MODULES:
                        import_violations.append(f"{rel}:{node.lineno} imports from {mod}")
                    elif len(parts) == 1:
                        for alias in node.names:
                            if alias.name in PRIVATE_MODULES:
                                import_violations.append(
                                    f"{rel}:{node.lineno} imports kestrel_ingest.{alias.name}"
                                )
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docs
            ):
                hits = set(APP_SCHEMA_RE.findall(node.value)) - IGNORED_APP_TOKENS
                if hits:
                    sql_violations.append(f"{rel}:{node.lineno} references {sorted(hits)}")

    assert not import_violations, (
        "Open-core ingest imports private workspace modules:\n" + "\n".join(import_violations)
    )
    assert not sql_violations, "Open-core ingest references app.* schema:\n" + "\n".join(
        sql_violations
    )
