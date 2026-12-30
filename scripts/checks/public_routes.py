"""List every route that opts out of auth with `route.public(...)` (AGENTS.md rule 17).

CI writes the list to the job summary of each pull request. With --summary FILE it appends
there in Markdown; otherwise it prints to stdout. This is a report, not a gate.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

APP_DIR = Path("apps/web/app")
ROUTE_FILES = {"page.tsx", "page.ts", "route.ts", "route.tsx"}
MARKER = re.compile(r"\broute\.public\s*\(")


def route_path(file: Path, app_dir: Path) -> str:
    parts = [p for p in file.relative_to(app_dir).parent.parts if not p.startswith("(")]
    return "/" + "/".join(parts)


def public_routes(repo: Path) -> list[str]:
    app_dir = repo / APP_DIR
    found = []
    for file in sorted(app_dir.rglob("*")):
        if file.name in ROUTE_FILES and MARKER.search(file.read_text()):
            found.append(f"{route_path(file, app_dir)} ({file.relative_to(repo)})")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--summary", type=Path, help="append Markdown to this file")
    args = parser.parse_args(argv)

    routes = public_routes(args.repo)
    lines = ["### Public routes", ""] + [f"- `{r}`" for r in routes] if routes else []
    text = "\n".join(lines or ["### Public routes", "", "none"]) + "\n"
    if args.summary:
        with args.summary.open("a") as out:
            out.write(text)
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
