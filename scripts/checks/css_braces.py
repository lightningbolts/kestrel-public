"""Fail on a stylesheet whose braces do not balance, or whose rules nest by accident.

Merges have dropped a closing brace in apps/web/app/globals.css more than once, which silently
pulls every later rule into the @media block above it. This tokenizes each tracked CSS file in the
web app (comments and strings removed) and fails on:

- a `}` with no open block, or a block still open at the end of the file;
- a block opened inside a style rule (the stylesheet uses no CSS nesting, so this is a lost `}`);
- an @media or @supports block inside another one (the same symptom, one level up).

A block inside @keyframes (from, to, 50%) and a rule inside @media are fine.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOTS = ("apps/web/",)
SKIP = re.compile(r"(^|/)(node_modules|\.next|\.open-next)/")
CONDITIONAL = ("@media", "@supports", "@container", "@layer")
# Comments, then single- and double-quoted strings (with escapes), as one alternation so a quote
# inside a comment or a comment marker inside a string is not misread.
TOKENS = re.compile(r"/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|[{};]", re.DOTALL)


@dataclass(frozen=True)
class Problem:
    path: str
    line: int
    message: str


def check_text(path: str, source: str) -> list[Problem]:
    problems: list[Problem] = []
    # Each open block: (kind, prelude, line). kind is "at" for an at-rule, "rule" otherwise.
    stack: list[tuple[str, str, int]] = []
    start = 0  # where the current prelude (selector or at-rule) begins

    def line_at(pos: int) -> int:
        return source.count("\n", 0, pos) + 1

    for m in TOKENS.finditer(source):
        tok = m.group(0)
        if tok.startswith(("/*", '"', "'")):
            continue
        if tok == ";":
            start = m.end()
            continue
        if tok == "{":
            prelude = " ".join(TOKENS.sub(" ", source[start : m.start()]).split())
            line = line_at(m.start())
            kind = "at" if prelude.startswith("@") else "rule"
            parent = stack[-1] if stack else None
            if parent and parent[0] == "rule":
                problems.append(
                    Problem(
                        path,
                        line,
                        f"`{prelude or '{'}` opens inside the rule `{parent[1]}` from line"
                        f" {parent[2]}; that rule is probably missing its `}}`",
                    )
                )
            if parent and parent[1].startswith(CONDITIONAL) and prelude.startswith(CONDITIONAL):
                problems.append(
                    Problem(
                        path,
                        line,
                        f"`{prelude}` sits inside `{parent[1]}` from line {parent[2]};"
                        " that block is probably missing its `}`",
                    )
                )
            stack.append((kind, prelude, line))
            start = m.end()
            continue
        # tok == "}"
        if not stack:
            problems.append(Problem(path, line_at(m.start()), "`}` closes no open block"))
        else:
            stack.pop()
        start = m.end()

    for _kind, prelude, line in stack:
        problems.append(Problem(path, line, f"`{prelude}` is never closed"))
    return problems


def wanted(rel: str) -> bool:
    return rel.startswith(ROOTS) and rel.endswith(".css") and not SKIP.search(rel)


def tracked_files(repo: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [p for p in out.split("\0") if p]


def check_repo(repo: Path, paths: list[str] | None = None) -> list[Problem]:
    found: list[Problem] = []
    for rel in paths if paths is not None else tracked_files(repo):
        file = repo / rel
        if wanted(rel) and file.is_file():
            found += check_text(rel, file.read_text(encoding="utf-8"))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("paths", nargs="*", help="files to check instead of every tracked file")
    args = parser.parse_args(argv)

    found = check_repo(args.repo, args.paths or None)
    for p in found:
        print(f"FAIL {p.path}:{p.line}: {p.message}")
    if found:
        return 1
    print("css brace check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
