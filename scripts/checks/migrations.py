"""Fail when the Alembic revisions in this tree do not form one chain (decision 0153).

The rule: revision ids are unique, every `down_revision` names a revision in the tree, and the
history has exactly one base and exactly one head. Ids may take any form. Old migrations use
`0001` to `0028` and `k32_vote_casts_vote`; new ones use `k<task>_<slug>` (AGENTS.md rule 23), so
two branches started together never pick the same id. A branch whose migration does not follow
the current head still fails here, because CI checks the pull request merged with main and that
tree has two heads.

Each revision is a `.py` stub with a `.sql` file of the same name (sqlfile.py), and its id must
fit `alembic_version.version_num`, which is varchar(32).

Usage: migrations.py [versions directory]
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

VERSIONS = Path("packages/schema/alembic/versions")
MAX_ID = 32  # alembic_version.version_num is varchar(32)


@dataclass(frozen=True)
class Revision:
    path: str
    revision: str
    down: tuple[str, ...]


def _value(node: ast.expr, path: str, name: str) -> tuple[str, ...] | None:
    try:
        value = ast.literal_eval(node)
    except ValueError:
        raise ValueError(f"{path}: {name} must be a literal") from None
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, tuple | list) and all(isinstance(v, str) for v in value):
        return tuple(value)
    raise ValueError(f"{path}: {name} must be a string, a tuple of strings, or None")


def parse(path: str, source: str) -> Revision:
    """The revision and down_revision a stub assigns at module level."""
    found: dict[str, tuple[str, ...] | None] = {}
    for node in ast.parse(source, filename=path).body:
        target: ast.expr | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and value is not None:
            if target.id in ("revision", "down_revision"):
                found[target.id] = _value(value, path, target.id)
    rev = found.get("revision")
    if not rev or len(rev) != 1:
        raise ValueError(f'{path}: no single `revision = "..."` at module level')
    if "down_revision" not in found:
        raise ValueError(f"{path}: no `down_revision` at module level")
    return Revision(path, rev[0], found["down_revision"] or ())


def problems(revisions: list[Revision], sql_files: set[str]) -> list[str]:
    """Every way these revisions fail to form one chain, as messages."""
    out: list[str] = []
    by_id: dict[str, Revision] = {}
    for r in revisions:
        if r.revision in by_id:
            out.append(
                f"{r.path} and {by_id[r.revision].path} both use revision id {r.revision!r}."
                " Give the newer one its own id, k<task>_<slug> (AGENTS.md rule 23)."
            )
        else:
            by_id[r.revision] = r
        if len(r.revision) > MAX_ID:
            out.append(
                f"{r.path}: revision id {r.revision!r} is {len(r.revision)} characters;"
                f" alembic_version holds at most {MAX_ID}."
            )
        if str(Path(r.path).with_suffix(".sql")) not in sql_files:
            out.append(f"{r.path} has no .sql file of the same name (sqlfile.py runs it).")
    for r in revisions:
        for d in r.down:
            if d not in by_id:
                out.append(f"{r.path} follows {d!r}, which no revision in the tree has.")
    if not revisions:
        return out
    bases = sorted(r.path for r in revisions if not r.down)
    if len(bases) != 1:
        out.append(f"Alembic history needs exactly one base, found {len(bases)}: {bases}")
    followed = {d for r in revisions for d in r.down}
    heads = sorted(r for r in by_id if r not in followed)
    if len(heads) != 1:
        out.append(
            f"Alembic history needs exactly one head, found {len(heads)}: {heads}."
            " Point the newer migration's down_revision at the other head."
        )
    if cycle := _cycle(by_id):
        out.append(f"Alembic history has a cycle through {cycle}; a revision cannot follow itself.")
    return out


def _cycle(by_id: dict[str, Revision]) -> list[str]:
    """The revisions left when every one reachable from a base is taken away (Kahn's sort)."""
    children: dict[str, list[str]] = {r: [] for r in by_id}
    waiting = {}
    for r in by_id.values():
        parents = [d for d in r.down if d in by_id]
        waiting[r.revision] = len(parents)
        for d in parents:
            children[d].append(r.revision)
    ready = [r for r, n in waiting.items() if n == 0]
    while ready:
        for child in children[ready.pop()]:
            waiting[child] -= 1
            if waiting[child] == 0:
                ready.append(child)
    return sorted(r for r, n in waiting.items() if n > 0)


def main() -> int:
    versions = Path(sys.argv[1]) if len(sys.argv) > 1 else VERSIONS
    revisions: list[Revision] = []
    errors: list[str] = []
    for path in sorted(versions.glob("*.py")):
        try:
            revisions.append(parse(str(path), path.read_text(encoding="utf-8")))
        except (SyntaxError, ValueError) as bad:
            errors.append(str(bad))
    sql_files = {str(p) for p in versions.glob("*.sql")}
    errors += problems(revisions, sql_files)
    for e in errors:
        print(e, file=sys.stderr)
    if not errors:
        print(f"{len(revisions)} Alembic revisions form one chain with one head.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
