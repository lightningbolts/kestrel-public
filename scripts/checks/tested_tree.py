"""Whether a pull request's ci already passed on exactly this code (decision 0922).

A pull request's ci tests the merge of its branch and main. When it passes, it stores an artifact
named after that merge's git tree: the hash of every file's path, mode and contents. After the pull
request merges, main's ci asks here whether the tree it checked out is one of those. If it is, the
same tests would run on the same files, so ci skips them. If any file differs by one byte, or
anything about the lookup fails, everything runs.

Usage: tested_tree.py <tree>   prints `same=true` or `same=false` for $GITHUB_OUTPUT.
Needs GH_TOKEN and GITHUB_REPOSITORY, and only the standard library.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from typing import Any

PREFIX = "tested-tree-"
WORKFLOW = ".github/workflows/ci.yml"


def gh(path: str) -> Any:
    done = subprocess.run(
        ["gh", "api", path], check=True, capture_output=True, text=True, timeout=60
    )
    return json.loads(done.stdout)


def passed_run(tree: str, repo: str, get: Callable[[str], Any] = gh) -> str | None:
    """The address of a pull request's ci run that passed on `tree`, or None."""
    if not re.fullmatch(r"[0-9a-f]{40}", tree):
        return None
    listed = get(f"repos/{repo}/actions/artifacts?name={PREFIX}{tree}&per_page=20")
    for artifact in listed["artifacts"]:
        if artifact["expired"] or artifact["name"] != PREFIX + tree:
            continue
        run = get(f"repos/{repo}/actions/runs/{artifact['workflow_run']['id']}")
        if (
            run["path"].split("@")[0] == WORKFLOW
            and run["event"] == "pull_request"
            and run["status"] == "completed"
            and run["conclusion"] == "success"
            and (run["head_repository"] or {}).get("full_name") == repo
        ):
            return str(run["html_url"])
    return None


def main(argv: list[str], get: Callable[[str], Any] = gh) -> int:
    try:
        found = passed_run(argv[0], os.environ["GITHUB_REPOSITORY"], get)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as e:
        print(f"lookup failed ({type(e).__name__}), so everything runs", file=sys.stderr)
        found = None
    if found:
        print(f"this exact code passed in {found}", file=sys.stderr)
    print(f"same={'true' if found else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
