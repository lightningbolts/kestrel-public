"""K-684: no statute code may name a year in a string literal.

A code is republished every year. On 2026-12-09 the Indiana adapter still read the empty 2025
edition because `YEAR = "2025"` was written in, and `statutes check` defaulted to the 2025-2026
Washington biennium. Every year an adapter reads has to come from the source (an index, an API, a
stated edition) or from today's date. A literal that must stay (a fallback when the source cannot
be read) is listed in `ALLOWED` with its reason; docstrings and comments are not checked.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "kestrel_ingest" / "statutes"
YEAR = re.compile(r"(?<!\d)(19[89]\d|20\d\d)(?!\d)")

# "<file relative to statutes/>:<constant name>" -> why a fixed year is safe there.
ALLOWED = {
    "states/co.py:ZIP": "fallback only; the plan takes the newest archive the index links",
    "states/ia.py:_XHTML": "the XHTML namespace URI, not an edition",
}


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _owner(tree: ast.AST, target: ast.AST) -> str:
    """The module-level name a literal is assigned to, or its line."""
    for node in tree.body:  # type: ignore[attr-defined]
        if isinstance(node, ast.Assign) and any(n is target for n in ast.walk(node.value)):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if names:
                return names[0]
    return f"line {getattr(target, 'lineno', '?')}"


def _years(text: str) -> list[str]:
    # A regex escape such as – is not a year.
    return YEAR.findall(re.sub(r"\\u[0-9a-fA-F]{4}", "", text))


def fixed_years() -> list[str]:
    found: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text())
        docs = _docstrings(tree)
        for node in ast.walk(tree):
            if id(node) in docs or not isinstance(node, ast.Constant):
                continue
            if not isinstance(node.value, str) or not _years(node.value):
                continue
            key = f"{path.relative_to(ROOT).as_posix()}:{_owner(tree, node)}"
            if key not in ALLOWED:
                found.append(f"{key}: {node.value[:80]!r}")
    return found


def test_no_statute_code_names_a_year() -> None:
    assert fixed_years() == []


def test_the_check_sees_a_fixed_year() -> None:
    assert _years('"https://example.gov/ic/2025/Title_1.html"') == ["2025"]
    assert _years(r"'[–-]'") == []


def test_every_allowance_still_exists() -> None:
    for key in ALLOWED:
        path, name = key.split(":")
        assert f"{name} = " in (ROOT / path).read_text(), key
