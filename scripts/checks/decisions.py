"""Fail when two decision files in docs/decisions/ share a number (decision 0156).

Sessions working in parallel each take "the next number", so two pull requests can add the same
NNNN. The repeats already on main stay as they are, because other files cite them by number;
any new repeat, including a third file on a known number, fails. In CI the tree is the pull
request merged with main, so a branch whose number main has since taken fails here.
scripts/checks/migration_collisions.py catches two open pull requests that take one number.

Usage: decisions.py           check
       decisions.py --next    print the next number free here, on origin/main, and in open PRs
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

DECISIONS = Path("docs/decisions")
NAME = re.compile(r"^(\d{4})-[a-z0-9][a-z0-9-]*\.md$")

# Repeats that merged before this check. Leave them; never add to this list.
KNOWN = frozenset(
    {
        "0033-billstatus-first-run.md",
        "0033-hosting-sizes-and-maplibre-map.md",
        "0034-page-layout-and-paging.md",
        "0034-production-backfills.md",
        "0046-congress-text-and-text-backfill.md",
        "0046-watchlist-and-follow-alerts.md",
        "0098-bill-activity-shaded-by-quartile.md",
        "0098-vermont-votes-from-legislature-vermont-gov.md",
        "0099-map-borders-full-screen-senate.md",
        "0099-version-comparison-ui.md",
        "0153-conflict-proof-migrations-and-task-status.md",
        "0153-house-floor-and-faster-roll-calls.md",
        "0153-national-home.md",
    }
)


def next_number(names: list[str]) -> str:
    numbers = [int(m.group(1)) for n in names if (m := NAME.match(n))]
    return f"{max(numbers, default=0) + 1:04d}"


def check(names: list[str], known: frozenset[str] = KNOWN) -> list[str]:
    errors = []
    by_number: dict[str, list[str]] = defaultdict(list)
    for name in names:
        if (m := NAME.match(name)) is None:
            errors.append(
                f"{DECISIONS}/{name}: name it NNNN-short-title.md (four digits, lower case)"
            )
        else:
            by_number[m.group(1)].append(name)
    free = next_number(names)
    for number, files in sorted(by_number.items()):
        if len(files) > 1 and not set(files) <= known:
            errors.append(
                f"{DECISIONS}: {number} is used by {', '.join(sorted(files))}."
                f" Renumber the newer one to {free} and update its references."
            )
    return errors


def open_pr_names() -> list[str]:
    """Decision files that open pull requests add, so --next skips numbers they hold.

    Best effort: without gh, or offline, this returns nothing and --next uses the tree alone.
    """
    try:
        out = subprocess.run(
            ["gh", "pr", "list", "--state", "open", "--limit", "200", "--json", "files"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [
        Path(f["path"]).name
        for pr in json.loads(out)
        for f in pr.get("files") or []
        if f["path"].startswith(f"{DECISIONS}/")
    ]


def main_names() -> list[str]:
    """Decision files on origin/main, so --next on a branch behind main skips merged numbers.

    Best effort: fetches main first; offline or without a remote, this returns nothing.
    """
    try:
        subprocess.run(
            ["git", "fetch", "-q", "origin", "main"], check=False, capture_output=True, timeout=30
        )
        out = subprocess.run(
            ["git", "ls-tree", "--name-only", "origin/main", f"{DECISIONS}/"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [Path(line).name for line in out.splitlines() if line]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--next",
        action="store_true",
        help="print the next number free here, on origin/main, and in open PRs",
    )
    args = parser.parse_args(argv)
    names = sorted(p.name for p in DECISIONS.iterdir() if p.is_file())
    if args.next:
        print(next_number(names + main_names() + open_pr_names()))
        return 0
    errors = check(names)
    for e in errors:
        print(f"FAIL {e}", file=sys.stderr)
    if errors:
        return 1
    print(f"decisions check passed ({len(names)} files, next free number {next_number(names)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
