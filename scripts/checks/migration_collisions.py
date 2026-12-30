"""Fail a pull request whose new migration or decision collides with an older open pull request.

Main does not require a branch to be up to date before it merges (decision 0134), so two pull
requests can each pass CI and still break main together: two Alembic migrations that both follow
the same revision give Alembic two heads, and two Drizzle migrations with the same number fight
over one slot in the journal. This check compares the migrations this pull request adds with
those every other open pull request into main adds. When two collide, the older pull request
(the lower number) keeps its migration and this one fails until the older one merges and this
one follows it.

New Alembic ids are `k<task>_<slug>` (decision 0153), so two pull requests rarely claim one
revision id; the usual collision is two migrations after the same revision, fixed after the older
one merges by pointing this one's down_revision at it (one line, no file renamed).
scripts/checks/migrations.py checks the tree itself.

Decision files collide the same way: two pull requests that each take the next number add two
files with one NNNN (decision 0156). The newer one renumbers; scripts/checks/decisions.py checks
the tree itself.

Usage (CI, pull_request events only): migration_collisions.py --pr <number>
Needs GH_TOKEN and GITHUB_REPOSITORY in the environment.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass

ALEMBIC = re.compile(r"^packages/schema/alembic/versions/[^/]+\.py$")
DRIZZLE = re.compile(r"^packages/schema/drizzle/(\d{4})_[^/]+\.sql$")
DECISION = re.compile(r"^docs/decisions/(\d{4})-[^/]+\.md$")
FOLDERS = ("packages/schema/alembic/versions", "packages/schema/drizzle", "docs/decisions")
FILES_CAP = 100  # the most files `gh pr list --json files` returns for one pull request
REVISION = re.compile(r'^revision\s*(?::[^=]+)?=\s*["\']([^"\']+)["\']', re.M)
DOWN = re.compile(r'^down_revision\s*(?::[^=]+)?=\s*["\']([^"\']+)["\']', re.M)


@dataclass(frozen=True)
class Migration:
    pr: int
    path: str
    slot: str  # "alembic after <rev>", "alembic revision <id>", "drizzle <NNNN>", "decision <NNNN>"
    content: str


def slots(path: str, content: str) -> list[str]:
    """The places in the migration history this file claims."""
    if ALEMBIC.match(path):
        found = []
        if (down := DOWN.search(content)) is not None:
            found.append(f"alembic after {down.group(1)}")
        if (rev := REVISION.search(content)) is not None:
            found.append(f"alembic revision {rev.group(1)}")
        return found
    if (m := DRIZZLE.match(path)) is not None:
        return [f"drizzle {m.group(1)}"]
    if (m := DECISION.match(path)) is not None:
        return [f"decision {m.group(1)}"]
    return []


def migrations(pr: int, files: dict[str, str]) -> list[Migration]:
    return [
        Migration(pr, path, slot, body)
        for path, body in files.items()
        for slot in slots(path, body)
    ]


def collisions(mine: list[Migration], others: list[Migration]) -> list[tuple[Migration, Migration]]:
    """Pairs where an older pull request claims the same slot with a different file.

    The same file, byte for byte, in two pull requests (one built on the other) is not a collision.
    A decision collides under another name, even with the same text, and never under its own
    name (a stacked pull request may edit it).
    """
    found = []
    for a in mine:
        for b in others:
            if b.pr >= a.pr or b.slot != a.slot:
                continue
            if a.slot.startswith("decision "):
                if a.path != b.path:
                    found.append((a, b))
                continue
            if b.content != a.content:
                found.append((a, b))
    return found


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], check=check, capture_output=True, text=True)


def fetch_heads(numbers: list[int]) -> None:
    """Fetch main and every listed pull request's head in one git call.

    Reading files through git, not one contents API call per file, keeps the check inside the
    workflow token's rate limit when dozens of pull requests run CI at once.
    """
    refs = ["+refs/heads/main:refs/remotes/origin/main"]
    refs += [f"+refs/pull/{n}/head:refs/remotes/pr/{n}" for n in numbers]
    git("fetch", "--no-tags", "--quiet", "origin", *refs)


def paths_of(number: int, listed: list[str]) -> list[str]:
    """The files to look at for a pull request.

    `gh pr list --json files` returns at most 100 files, so a larger pull request could hide its
    migration. At that cap, read the folders this check covers from the fetched head instead;
    added_files() then skips what main already has.
    """
    if len(listed) < FILES_CAP:
        return listed
    head = f"refs/remotes/pr/{number}"
    return git("ls-tree", "-r", "--name-only", head, "--", *FOLDERS).stdout.splitlines()


def added_files(number: int, paths: list[str]) -> dict[str, str]:
    """The migration files this pull request adds (not ones already on main), by content.

    A file listed for the pull request but gone from its fetched head (it was pushed again since
    the listing) is skipped.
    """
    out: dict[str, str] = {}
    for path in paths:
        if not (ALEMBIC.match(path) or DRIZZLE.match(path) or DECISION.match(path)):
            continue
        if git("cat-file", "-e", f"refs/remotes/origin/main:{path}", check=False).returncode == 0:
            continue
        shown = git("show", f"refs/remotes/pr/{number}:{path}", check=False)
        if shown.returncode != 0:
            continue
        out[path] = shown.stdout
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pr", type=int, required=True)
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    prs = json.loads(
        gh(
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--base",
            "main",
            "--limit",
            "200",
            "--json",
            "number,files",
        )
    )
    fetch_heads([p["number"] for p in prs])
    mine: list[Migration] = []
    others: list[Migration] = []
    for p in prs:
        paths = [f["path"] for f in p.get("files") or []]
        files = added_files(p["number"], paths_of(p["number"], paths))
        (mine if p["number"] == args.pr else others).extend(migrations(p["number"], files))
    bad = collisions(mine, others)
    for a, b in bad:
        fix = (
            "Renumber this decision (make decision-number prints a free one)."
            if a.slot.startswith("decision ")
            else "Once it merges, point this migration's down_revision at its revision"
            " (a Drizzle migration: renumber it)."
        )
        print(
            f"{a.path} claims {a.slot}, and so does {b.path} in the older pull request #{b.pr}."
            f" {fix}",
            file=sys.stderr,
        )
    if not bad:
        print(f"No migration or decision in #{args.pr} collides with an older open pull request.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
