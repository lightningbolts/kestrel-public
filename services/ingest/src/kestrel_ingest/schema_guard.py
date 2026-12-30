"""Refuse to start a worker job while the database is behind the code's migrations (K-252).

    python -m kestrel_ingest.schema_guard [--sentinel PATH]

`infra/worker/run.sh` runs this before a worker command, once per deployed commit and database
(K-287, decision 0365): with `--sentinel`, a check that passed writes PATH, and run.sh skips the
guard while PATH exists. run.sh names PATH by the database URL's hash, the commit and the number
of migration files, so a new commit, a new migration or another database checks again. Once a
database reaches a commit's head it stays there (migrations only go forward), so the check
never has to be repeated for that pair. Code and schema reach production
by two paths: the deploy workflow applies the migrations, then checks the worker out at the
same commit (decision 0007), but a host that follows `main` by itself (the archbox stand-in,
whose `kc-update` timer fast-forwards every 10 minutes) can run a commit before its migrations
are applied. On 2026-11-28 that ran K-225's sponsor matcher 11 minutes before its migration
added `core.bill_sponsors.entity`, and every Arkansas bill in the run failed with `column
s.entity does not exist` (docs/decisions/0328-schema-guard-for-worker-jobs.md).

The check: the code's Alembic head, read from `packages/schema/alembic/versions` in this
checkout, against the revision the database records (`ingest.schema_revision()`). When the
database's revision is an older revision in the code's history, the job is skipped with exit
code 75 and run.sh exits 0, so the next start runs once the migrations are in. A database at
the head, or ahead of the code (a revision this checkout does not know: the normal state while
a deploy rolls out), lets the job run. So does a checkout with no versions directory, or no
database URL: nothing to compare.
"""

from __future__ import annotations

import ast
import os
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

SKIP = 75  # EX_TEMPFAIL: run.sh treats it as "not now", not as a failure


def versions_dir() -> Path | None:
    """`packages/schema/alembic/versions` of the checkout this package runs from."""
    override = os.environ.get("KESTREL_ALEMBIC_VERSIONS")
    if override:
        return Path(override)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "packages" / "schema" / "alembic" / "versions"
        if candidate.is_dir():
            return candidate
    return None


def _ids(node: ast.expr) -> tuple[str, ...]:
    value = ast.literal_eval(node)
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value)


def revisions(directory: Path) -> dict[str, tuple[str, ...]]:
    """Revision id -> its down revisions, from each stub's module-level assignments."""
    out: dict[str, tuple[str, ...]] = {}
    for path in sorted(directory.glob("*.py")):
        found: dict[str, tuple[str, ...]] = {}
        for node in ast.parse(path.read_text(), filename=str(path)).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name) and target.id in ("revision", "down_revision"):
                    found[target.id] = _ids(node.value)
        if found.get("revision"):
            out[found["revision"][0]] = found.get("down_revision", ())
    return out


def heads(graph: dict[str, tuple[str, ...]]) -> set[str]:
    """Revisions no other revision names as its down revision."""
    named = {d for downs in graph.values() for d in downs}
    return set(graph) - named


def ancestors(graph: dict[str, tuple[str, ...]], start: Iterable[str]) -> set[str]:
    """Every revision below `start` (not including `start` itself)."""
    seen: set[str] = set()
    stack = [d for s in start for d in graph.get(s, ())]
    while stack:
        rev = stack.pop()
        if rev in seen:
            continue
        seen.add(rev)
        stack.extend(graph.get(rev, ()))
    return seen


def behind(graph: dict[str, tuple[str, ...]], applied: Iterable[str]) -> set[str]:
    """The code's heads the database has not reached. Empty when it is at the head or ahead.

    A database revision this checkout does not know is newer than the code (migrations deploy
    first), so it counts as reaching every head."""
    applied = set(applied)
    if not applied or applied - set(graph):
        return set() if applied else heads(graph)
    reached = applied | ancestors(graph, applied)
    return heads(graph) - reached


def database_revisions(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute("select unnest(ingest.schema_revision())")
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return rows


def database_url() -> str | None:
    return os.environ.get("KESTREL_NORMALIZER_DATABASE_URL") or os.environ.get("DATABASE_URL")


def check(conn: Any, directory: Path | None) -> str | None:
    """None when the job may run, else the reason to skip it."""
    if directory is None or not directory.is_dir():
        return None
    graph = revisions(directory)
    applied = database_revisions(conn)
    missing = behind(graph, applied)
    if not missing:
        return None
    return (
        f"database schema is at {', '.join(sorted(applied)) or 'no revision'}, this code needs"
        f" {', '.join(sorted(missing))}: skipped until the deploy applies the migrations"
    )


def write_sentinel(path: Path, graph_heads: Iterable[str]) -> None:
    """Record a passed check at `path`, and remove older records of the same database (the
    part of the name before the first `-`). Never raises: without it the next start checks
    again."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        prefix = path.name.split("-", 1)[0] + "-"
        for old in path.parent.glob(prefix + "*"):
            if old != path:
                old.unlink(missing_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}")
        commit = os.environ.get("KESTREL_CODE_VERSION", "")
        tmp.write_text(f"{commit} {' '.join(sorted(graph_heads))}\n")
        tmp.replace(path)
    except OSError:
        pass


def main(argv: list[str], connect: Callable[[str], Any] | None = None) -> int:
    sentinel: Path | None = None
    if len(argv) == 2 and argv[0] == "--sentinel":
        sentinel = Path(argv[1])
    elif argv:
        print("usage: python -m kestrel_ingest.schema_guard [--sentinel PATH]", file=sys.stderr)
        return 2
    url = database_url()
    if not url:
        return 0
    if connect is None:
        from kestrel_ingest.db import connect as connect_db

        connect = connect_db
    directory = versions_dir()
    conn = connect(url)
    try:
        reason = check(conn, directory)
    finally:
        conn.close()
    if reason is None:
        if sentinel is not None and directory is not None and directory.is_dir():
            write_sentinel(sentinel, heads(revisions(directory)))
        return 0
    print(f"schema guard: {reason}")
    return SKIP


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
