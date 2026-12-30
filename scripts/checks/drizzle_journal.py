"""Fail when the Drizzle journal would make the migrator skip a migration (K-744, decision 0711).

The Drizzle migrator applies only the migrations whose journal "when" is later than the "when" of
the last migration it recorded in the database, so a migration whose "when" sorts before an earlier
entry's is skipped without an error in any database that already ran the earlier one. 0030 was
skipped in production that way. The rule: entries are numbered 0, 1, 2, ... in order, each tag
starts with its four-digit number and has a .sql file, and each "when" is later than the one before.

Usage: drizzle_journal.py [drizzle directory]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

DRIZZLE = Path("packages/schema/drizzle")

# Merged entries already out of order, with the later migration that applies their change. A merged
# migration is never edited (AGENTS.md rule 23), so these stay; the order check skips them and keeps
# the "when" before them as the bar for the next entry.
KNOWN_OUT_OF_ORDER = {"0030_ai_output_facts": "0031_ai_output_facts_apply"}


def problems(entries: list[dict[str, Any]], sql_files: set[str]) -> list[str]:
    found: list[str] = []
    last_when: int | None = None
    last_tag = ""
    for i, entry in enumerate(entries):
        tag = str(entry.get("tag", ""))
        when = entry.get("when")
        if entry.get("idx") != i:
            found.append(f"{tag}: idx is {entry.get('idx')}, expected {i}")
        if not tag.startswith(f"{i:04d}_"):
            found.append(f"{tag}: tag must start with {i:04d}_")
        if f"{tag}.sql" not in sql_files:
            found.append(f"{tag}: no {tag}.sql")
        if not isinstance(when, int):
            found.append(f"{tag}: when must be an integer")
            continue
        if tag in KNOWN_OUT_OF_ORDER:
            if KNOWN_OUT_OF_ORDER[tag] not in {str(e.get("tag")) for e in entries}:
                fix = KNOWN_OUT_OF_ORDER[tag]
                found.append(f"{tag}: out of order, and {fix}, which applies it, is missing")
            continue
        if last_when is not None and when <= last_when:
            found.append(
                f"{tag}: when {when} is not later than {last_tag}'s {last_when};"
                f" the migrator would skip it. Use {last_when + 1} or later."
            )
        last_when, last_tag = when, tag
    return found


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else DRIZZLE
    if not root.exists():
        print(f"drizzle journal: skipped (open-core mode, no {root})")
        return 0
    entries = json.loads((root / "meta" / "_journal.json").read_text())["entries"]
    sql_files = {p.name for p in root.glob("*.sql")}
    found = problems(entries, sql_files)
    for line in found:
        print(f"drizzle journal: {line}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
