"""Fail on a session-level setting of a Postgres variable (AGENTS.md rule 15).

Hyperdrive reuses connections, so a setting that outlives its transaction leaks one user's
identity into the next request. Allowed: set_config(name, value, true) and SET LOCAL.
Rejected:

* set_config(...) whose third argument is not the literal `true` (false, missing, or a variable).
* SET [SESSION] app.<name> ... (a plain SET lasts for the session).
* A role or database default for an app variable (ALTER ROLE or ALTER DATABASE with SET),
  which every new connection starts with.

Scans tracked files with code or SQL extensions. The check's own bad fixtures are skipped.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

EXTENSIONS = {".py", ".sql", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
SKIP_PREFIXES = ("scripts/checks/tests/fixtures/", "infra/openstates/")

SET_CONFIG = re.compile(r"\bset_config\s*\(", re.IGNORECASE)
SESSION_SET = re.compile(r"\bset\s+(?:session\s+)?(?!local\b)\"?app\.\w+", re.IGNORECASE)
ALTER_SET = re.compile(r"\balter\s+(?:role|user|database)\b[^;]*?\bset\s+\"?app\.", re.IGNORECASE)


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    text: str
    reason: str


def split_args(source: str, start: int) -> list[str] | None:
    """Split the call arguments that begin at source[start] (just after the open paren)."""
    depth, quote, current, args = 0, "", [], []
    i = start
    while i < len(source):
        ch = source[i]
        if quote:
            current.append(ch)
            if ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
            current.append(ch)
        elif ch in "([{":
            depth += 1
            current.append(ch)
        elif ch in ")]}":
            if depth == 0:
                args.append("".join(current).strip())
                return args
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
        i += 1
    return None


def scan_text(path: str, source: str) -> list[Violation]:
    found = []

    def line_of(pos: int) -> tuple[int, str]:
        line = source.count("\n", 0, pos) + 1
        return line, source.splitlines()[line - 1].strip()

    for match in SET_CONFIG.finditer(source):
        line, text = line_of(match.start())
        if text.startswith(("--", "#", "//", "*")) and "..." in text:
            continue  # prose in a comment that elides the arguments with "..."
        args = split_args(source, match.end())
        if args is None:
            found.append(Violation(path, line, text, "unterminated set_config call"))
        elif len(args) < 3 or args[2].lower() != "true":
            third = args[2] if len(args) >= 3 else "missing"
            found.append(
                Violation(path, line, text, f"set_config third argument is {third}, not true")
            )
    flagged = {v.line for v in found}
    for pattern, reason in (
        (ALTER_SET, "ALTER ... SET app.* sets a session default"),
        (SESSION_SET, "SET without LOCAL lasts for the session"),
    ):
        for match in pattern.finditer(source):
            line, text = line_of(match.start())
            if line not in flagged:  # one report per line
                flagged.add(line)
                found.append(Violation(path, line, text, reason))
    return found


def tracked_files(repo: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z"], check=True, capture_output=True, text=True
    ).stdout
    return [p for p in out.split("\0") if p]


def scan_repo(repo: Path, paths: list[str] | None = None) -> list[Violation]:
    found = []
    for rel in paths if paths is not None else tracked_files(repo):
        if Path(rel).suffix not in EXTENSIONS or rel.startswith(SKIP_PREFIXES):
            continue
        file = repo / rel
        if file.is_file():
            found += scan_text(rel, file.read_text(encoding="utf-8", errors="replace"))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("paths", nargs="*", help="files to scan instead of every tracked file")
    args = parser.parse_args(argv)

    found = scan_repo(args.repo, args.paths or None)
    for v in found:
        print(f"FAIL {v.path}:{v.line}: {v.reason}\n    {v.text}")
    if found:
        return 1
    print("set_config check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
