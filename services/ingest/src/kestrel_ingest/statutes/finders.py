"""Which version of each code's cite finder built its statute links (K-1050, decision 0917).

The links pass reads a bill version's sections again only when the version changed since its
links were built (`ingest.statute_link_versions`), or when the code's cite finder changed: its
version below differs from the one recorded. Bump a code's number whenever its finder changes.
`tests/test_k1050_link_reads.py` holds the fingerprint of each finder's source and fails until the
number is bumped with it, so a changed finder always gets one full pass of its code.

A finder is the function that turns a section into cites (`us_links.links_in` for the U.S. Code,
the adapter's `cites_in_text` for a state) plus the store's function that turns those into link
rows. The fingerprint covers their source, every Kestrel function or class they reach by name, the
source that binds every constant or pattern they read, and the value of every adapter attribute
they read, so a change to a helper or a regular expression counts too.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import inspect
import re
import sys
import types
from collections.abc import Callable
from typing import Any

# The U.S. Code's finder version. A state's is FINDER_VERSIONS[abbr], default 1.
US_FINDER_VERSION = 1
# dc 2: K-1190 reads the Uniform Commercial Code's cites (`28:2A-101`, `29A-101.01`).
# ct 2: K-1215 reads section numbers whose last part ends in letters (`14-296aa`).
FINDER_VERSIONS: dict[str, int] = {"ct": 2, "dc": 2}


def finder_tag(abbr: str) -> str:
    """The stored tag of a code's finder version: 'us:1', 'ca:1'."""
    version = US_FINDER_VERSION if abbr == "us" else FINDER_VERSIONS.get(abbr, 1)
    return f"{abbr}:{version}"


def _canon(value: Any) -> Any:
    """An adapter attribute in a form whose repr does not depend on hash order."""
    if isinstance(value, re.Pattern):
        return ("re", value.pattern, value.flags)
    if isinstance(value, set | frozenset):
        return ("set", sorted(repr(_canon(v)) for v in value))
    if isinstance(value, dict):
        return ("dict", sorted((repr(_canon(k)), repr(_canon(v))) for k, v in value.items()))
    if isinstance(value, list | tuple):
        return (type(value).__name__, [_canon(v) for v in value])
    if value is None or isinstance(value, str | int | float | bool | bytes):
        return value
    return None


def _names(code: types.CodeType) -> set[str]:
    found = set(code.co_names)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            found |= _names(const)
    return found


def _ours(obj: Any) -> bool:
    return str(getattr(obj, "__module__", "") or "").startswith("kestrel_ingest")


@functools.cache
def _module_tree(name: str) -> tuple[str, ast.Module]:
    source = inspect.getsource(sys.modules[name])
    return source, ast.parse(source)


def _assignment(module: str, name: str) -> tuple[list[str], set[str], str | None]:
    """The source of a module's top-level statements that bind `name`, the names they read, and
    the module it is imported from when it is imported instead."""
    source, tree = _module_tree(module)
    texts: list[str] = []
    reads: set[str] = set()
    origin = None
    for node in tree.body:
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            bound = {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
            if name in bound:
                texts.append(ast.get_source_segment(source, node) or "")
                if node.value is not None:
                    reads |= {n.id for n in ast.walk(node.value) if isinstance(n, ast.Name)}
        elif isinstance(node, ast.ImportFrom) and node.module:
            if any((a.asname or a.name) == name for a in node.names):
                origin = node.module
    return texts, reads - {name}, origin


def fingerprint(*starts: Callable[..., Any], owner: Any = None) -> str:
    """SHA-256 over the source of `starts` and of everything they reach (see the module doc):
    the Kestrel functions and classes they name, the source of the module-level statements that
    bind the constants they read (so a pattern built from a set hashes the same in every process),
    and the value of each attribute they read from `owner`, the adapter object behind `self`."""
    parts: list[str] = []
    seen: set[Any] = set()
    todo: list[tuple[str, Any]] = [("fn", getattr(f, "__func__", f)) for f in starts]
    while todo:
        kind, item = todo.pop(0)
        key = (kind, item if kind == "const" else id(item))
        if key in seen:
            continue
        seen.add(key)
        if kind == "const":
            module, name = item
            texts, reads, origin = _assignment(module, name)
            parts.extend(f"{module}.{name}: {t}" for t in texts)
            if origin and origin.startswith("kestrel_ingest") and origin in sys.modules:
                todo.append(("const", (origin, name)))
            for read in sorted(reads):
                value = vars(sys.modules[module]).get(read, _MISSING)
                todo.extend(_follow(module, read, value))
            continue
        fn = item
        parts.append(f"{fn.__module__}.{fn.__qualname__}\n{inspect.getsource(fn)}")
        if not isinstance(fn, types.FunctionType):
            continue
        for name in sorted(_names(fn.__code__)):
            todo.extend(_follow(fn.__module__, name, fn.__globals__.get(name, _MISSING)))
            if owner is not None:
                value = getattr(owner, name, _MISSING)
                target = getattr(value, "__func__", value)
                if isinstance(target, types.FunctionType | type):
                    if _ours(target):
                        todo.append(("fn", target))
                elif value is not _MISSING and not callable(value):
                    parts.append(f"self.{name} = {_canon(value)!r}")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _follow(module: str, name: str, value: Any) -> list[tuple[str, Any]]:
    """What a name a finder reads leads to: a Kestrel function or class, or a constant's binding."""
    if value is _MISSING or isinstance(value, types.ModuleType):
        return []
    target = getattr(value, "__func__", value)
    if isinstance(target, types.FunctionType | type):
        return [("fn", target)] if _ours(target) else []
    if callable(value):
        return []
    return [("const", (module, name))]


_MISSING = object()
