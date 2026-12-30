"""The worker server's self-update: which commit of main to run, and the record of it (K-439).

    python -m kestrel_ingest.deploy_target target [--applied REV,REV]
    python -m kestrel_ingest.deploy_target record --status succeeded|failed [--target SHA]
        [--from SHA] [--error TEXT]
    python -m kestrel_ingest.deploy_target status

`infra/worker/update.sh` runs these every 10 minutes and at boot (decision 0497):

* `target` prints the newest commit on origin/main's first-parent line after HEAD whose Alembic
  migrations production has applied, or HEAD when there is none. It stops at the first commit
  the schema guard would refuse (`schema_guard.behind`), so the worker never runs code ahead of
  its migrations: only CI migrates (decision 0007). With no database URL it prints the newest
  commit, as the archbox's `kc_target.py` did. `--applied` names the database's revisions
  instead of reading them.
* `record` writes one `ingest.runs` row, adapter `worker-deploy`: the commit the host runs
  (`code_version`), the host, and in `counts` the target and `behind_since`, the commit time of
  the oldest deployable commit the host has not reached (null when it is current). The health
  check reads the newest row and opens an incident when the host has been behind for over an
  hour, or has not checked for an hour (`kestrel_ingest.health.check`). Without a database URL
  it records nothing.
* `status` prints the worker's deployed commit next to main's tip, for the status script.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest import schema_guard

ADAPTER = "worker-deploy"
VERSIONS = "packages/schema/alembic/versions"
MAIN = "origin/main"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def new_commits(repo: Path, base: str = "HEAD", tip: str = MAIN) -> list[str]:
    """First-parent commits after `base` up to `tip`, oldest first."""
    return git(repo, "rev-list", "--first-parent", "--reverse", f"{base}..{tip}").split()


def graph_at(repo: Path, commit: str) -> dict[str, tuple[str, ...]]:
    """The Alembic revision graph of `commit`'s migrations, read without a checkout."""
    out = subprocess.run(
        ["git", "-C", str(repo), "archive", commit, VERSIONS], capture_output=True, check=False
    )
    if out.returncode != 0:  # no versions directory at that commit
        return {}
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
        for member in tar.getmembers():
            name = Path(member.name)
            if member.isfile() and name.suffix == ".py" and name.parent == Path(VERSIONS):
                data = tar.extractfile(member)
                if data is not None:
                    (Path(tmp) / name.name).write_bytes(data.read())
        return schema_guard.revisions(Path(tmp))


def pick(repo: Path, applied: Iterable[str] | None, tip: str = MAIN) -> str:
    """The newest deployable commit: HEAD, or a first-parent commit after it whose migrations
    `applied` has reached. `applied` None means no database to ask: the newest commit."""
    head = git(repo, "rev-parse", "HEAD")
    commits = new_commits(repo, "HEAD", tip)
    if not commits:
        return head
    if applied is None:
        return commits[-1]
    applied = list(applied)
    # Only a commit that changes the versions directory can change the verdict.
    touched = set(
        git(repo, "log", "--first-parent", "--format=%H", f"HEAD..{tip}", "--", VERSIONS).split()
    )
    target = head
    ok: bool | None = None
    for c in commits:
        if ok is None or c in touched:
            ok = not schema_guard.behind(graph_at(repo, c), applied)
        if not ok:
            break
        target = c
    return target


def behind_since(repo: Path, target: str | None, tip: str = MAIN) -> datetime | None:
    """When the oldest commit the host should have and does not was committed: the first
    first-parent commit after HEAD toward `target` (toward `tip` when the target is unknown).
    None when the host is at the target."""
    head = git(repo, "rev-parse", "HEAD")
    if target == head:
        return None
    commits = new_commits(repo, "HEAD", target or tip)
    if not commits:
        return None
    return datetime.fromisoformat(git(repo, "show", "-s", "--format=%cI", commits[0]))


def _connect(url: str) -> Any:
    from kestrel_ingest.db import connect

    return connect(url)


def record(
    conn: Any,
    repo: Path,
    status: str,
    target: str | None,
    old: str | None,
    error: str | None,
    host: str,
    now: datetime,
) -> None:
    head = git(repo, "rev-parse", "HEAD")
    since = behind_since(repo, target)
    counts = {
        "target": target,
        "from": old,
        "deployed": bool(old) and old != head,
        "behind_since": since.isoformat() if since else None,
    }
    errors = [{"ref": "", "error": error[:500]}] if error else []
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, kind, status, started_at, finished_at, counts, errors,"
        " code_version, host, pid) values (%s, 'live', %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s,"
        " %s)",
        (
            ADAPTER,
            status,
            now,
            now,
            json.dumps(counts, sort_keys=True),
            json.dumps(errors),
            head,
            host,
            os.getpid(),
        ),
    )
    conn.commit()


LATEST_SQL = (
    "select code_version, host, status, finished_at, counts from ingest.runs"
    " where adapter = %s order by started_at desc limit 1"
)


def status_line(conn: Any, repo: Path) -> str:
    cur = conn.cursor()
    cur.execute(LATEST_SQL, (ADAPTER,))
    row = cur.fetchone()
    conn.commit()
    main = git(repo, "rev-parse", "--short", MAIN)
    if row is None:
        return f"worker: no deploy recorded; main {main}"
    commit, host, status, at, counts = row
    counts = counts if isinstance(counts, dict) else json.loads(counts)
    since = counts.get("behind_since")
    lag = f", behind since {since}" if since else ", current"
    when = at.strftime("%Y-%m-%d %H:%M UTC") if at else "?"
    return f"worker {host}: {commit[:8]} ({status} check {when}{lag}); main {main}"


def _arg(argv: list[str], name: str) -> str | None:
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def main(argv: list[str], connect: Callable[[str], Any] = _connect) -> int:
    repo = Path(os.environ.get("KESTREL_REPO") or Path.cwd())
    command = argv[0] if argv else ""
    url = os.environ.get("KESTREL_INGEST_DATABASE_URL") or schema_guard.database_url()
    if command == "target":
        given = _arg(argv, "--applied")
        applied: list[str] | None
        if given is not None:
            applied = [x for x in given.split(",") if x]
        elif schema_guard.database_url():
            conn = connect(schema_guard.database_url() or "")
            try:
                applied = schema_guard.database_revisions(conn)
            finally:
                conn.close()
        else:
            applied = None
        print(pick(repo, applied))
        return 0
    if command == "record":
        status = _arg(argv, "--status") or "failed"
        if status not in ("succeeded", "failed"):
            print(f"deploy_target: unknown status {status}", file=sys.stderr)
            return 2
        if not url:
            print("deploy_target: no database URL, nothing recorded")
            return 0
        from kestrel_ingest.pipeline.run_guard import host

        conn = connect(url)
        try:
            record(
                conn,
                repo,
                status,
                _arg(argv, "--target") or None,
                _arg(argv, "--from") or None,
                _arg(argv, "--error") or None,
                host(),
                datetime.now(UTC),
            )
        finally:
            conn.close()
        return 0
    if command == "status":
        if not url:
            print("deploy_target: no database URL", file=sys.stderr)
            return 1
        conn = connect(url)
        try:
            print(status_line(conn, repo))
        finally:
            conn.close()
        return 0
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
