"""Fail on a page load where the web app should navigate in place (K-645, decision 0657).

A toggle, a pager, or a menu that changes the view only changes the content under it; it never
reloads the page. Code that opens another page of the site outside a link uses the router
(apps/web/lib/softNav.ts), so the document stays. This check fails on:

- `window.location.assign(...)`, `location.replace(...)`, `location.href = ...`, or
  `window.location = ...` in apps/web/app, apps/web/components, or apps/web/lib, outside the
  allowlist below, each entry with its reason;
- a raw `<a href="/...">` in a component or page that has in-place view switches (it uses
  `scroll={false}` or `data-keep-scroll`): such a file links with next/link, so a raw anchor
  there is a full page load where the reader expects the view to change in place.

Test files are skipped.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".mjs"}
ROOTS = ("apps/web/app/", "apps/web/components/", "apps/web/lib/")
SKIP = re.compile(r"(^|/)(test|tests|__tests__|fixtures)/|\.test\.[jt]sx?$|\.spec\.[jt]sx?$")

# A page load: location.assign/replace, or an assignment to location.href or window.location.
LOAD = re.compile(
    r"\blocation\s*\.\s*(?:assign|replace)\s*\("
    r"|\blocation\s*\.\s*href\s*=(?!=)"
    r"|\b(?:window|document)\s*\.\s*location\s*=(?!=)"
)
# A file with in-place view switches.
VIEW_SWITCH = re.compile(r"data-keep-scroll|scroll=\{false\}")
# A raw anchor to a path of this site ("/x", not "//host").
RAW_ANCHOR = re.compile(r"""<a\s[^>]*?\bhref=(?:"|\{\s*["'`])/(?!/)""")

# Files allowed a page load, each with its reason.
ALLOWED_LOADS: dict[str, str] = {
    "apps/web/components/SignInForm.tsx": (
        "After sign-in the whole page must load again so the server reads the new session cookie."
    ),
    "apps/web/lib/keepScroll.ts": (
        "The K-644 head script finishes a click that a full reload lost (decision 0656); it runs "
        "before React, where there is no router."
    ),
    "apps/web/lib/toggleGuard.ts": (
        "The head guard's last resort (decision 0672): a view-switch click that no router took "
        "within 10 s, because the page's scripts failed, goes ahead as the plain link it is."
    ),
}


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    text: str
    why: str


def _line(source: str, offset: int) -> tuple[int, str]:
    line = source.count("\n", 0, offset) + 1
    return line, source.splitlines()[line - 1].strip()


def scan_text(path: str, source: str) -> list[Violation]:
    found = []
    if path not in ALLOWED_LOADS:
        for match in LOAD.finditer(source):
            line, text = _line(source, match.start())
            found.append(Violation(path, line, text, "a page load; navigate with lib/softNav.ts"))
    if path.endswith((".tsx", ".jsx")) and VIEW_SWITCH.search(source):
        for match in RAW_ANCHOR.finditer(source):
            line, text = _line(source, match.start())
            why = "a raw <a> beside in-place view switches; use next/link"
            found.append(Violation(path, line, text, why))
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
        print(f"FAIL {v.path}:{v.line}: {v.why}\n    {v.text}")
    if found:
        print("A page load with a recorded reason goes in ALLOWED_LOADS in soft_nav.py.")
        return 1
    print("soft-nav check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
