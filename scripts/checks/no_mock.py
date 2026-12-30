"""Fail on mock data outside tests (AGENTS.md rule 10).

No route or component may return data marked `source: 'mock'`. Scans the tracked web app code,
skipping test files and test fixtures. A page with no data says so instead.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json"}
ROOTS = ("apps/web/",)
SKIP = re.compile(r"(^|/)(test|tests|__tests__|fixtures)/|\.test\.[jt]sx?$|\.spec\.[jt]sx?$")
MOCK = re.compile(r"""["']?\bsource["']?\s*[:=]\s*["'`]mock["'`]""", re.IGNORECASE)


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    text: str


def scan_text(path: str, source: str) -> list[Violation]:
    found = []
    for match in MOCK.finditer(source):
        line = source.count("\n", 0, match.start()) + 1
        found.append(Violation(path, line, source.splitlines()[line - 1].strip()))
    return found


def wanted(rel: str) -> bool:
    return rel.startswith(ROOTS) and Path(rel).suffix in EXTENSIONS and not SKIP.search(rel)


def tracked_files(repo: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [p for p in out.split("\0") if p]


def scan_repo(repo: Path, paths: list[str] | None = None) -> list[Violation]:
    found = []
    for rel in paths if paths is not None else tracked_files(repo):
        file = repo / rel
        if wanted(rel) and file.is_file():
            found += scan_text(rel, file.read_text(encoding="utf-8", errors="replace"))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("paths", nargs="*", help="files to scan instead of every tracked file")
    args = parser.parse_args(argv)

    found = scan_repo(args.repo, args.paths or None)
    for v in found:
        print(f"FAIL {v.path}:{v.line}: data marked source 'mock' outside a test\n    {v.text}")
    if found:
        return 1
    print("no-mock check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
