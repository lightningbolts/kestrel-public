"""Remove the git worktrees whose work is already on GitHub (`make prune-worktrees`, decision 0488).

Agent sessions make a worktree per task (the app's `.claude/worktrees/<task>-<hash>`, subagents'
`.claude/worktrees/agent-<id>`, and `~/Code/kestrel-k<n>` checkouts made by hand), and nothing
removed them after the pull request merged: 57 of them held 62 GB on 2026-12-03.

A worktree is removed only when all of these hold:
1. It is not the main checkout and not locked (`git worktree lock`).
2. No process has it as its working directory or holds a file open in it (lsof).
3. `git status` is empty, untracked files included. Ignored files (node_modules, .venv) don't count.
4. Its HEAD is on a remote branch, or HEAD is exactly the last commit of a merged pull request
   (a squash merge leaves the branch's own commits off main, and --delete-branch removes the remote
   branch).
5. Its HEAD and reflog have not changed for --grace-hours, so a session that just merged and is
   still at work keeps its checkout. --pr skips this wait for that pull request's worktrees. (Not
   the index: any `git status`, an editor's included, rewrites it.)

Local branches stay, so a removed worktree comes back with `git worktree add <path> <branch>`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Worktree:
    path: str
    head: str
    branch: str
    locked: bool


def _git(repo: str | Path, *args: str, check: bool = True) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=check
    )
    return out.stdout.strip()


def worktrees(repo: str | Path) -> list[Worktree]:
    """Every linked worktree of the repo, without the main checkout and without missing ones."""
    found: list[Worktree] = []
    for block in _git(repo, "worktree", "list", "--porcelain").split("\n\n")[1:]:
        fields = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines())
        if "worktree" not in fields or "prunable" in fields or "bare" in fields:
            continue
        branch = fields.get("branch", "").removeprefix("refs/heads/")
        found.append(
            Worktree(fields["worktree"], fields.get("HEAD", ""), branch, "locked" in fields)
        )
    return found


def open_paths() -> set[str] | None:
    """Working directories and open files of every process we can see, or None without lsof."""
    lsof = shutil.which("lsof") or next(
        (p for p in ("/usr/sbin/lsof", "/usr/bin/lsof") if Path(p).exists()), None
    )
    if not lsof:
        return None
    out = subprocess.run([lsof, "-w", "-Fn"], capture_output=True, text=True, check=False).stdout
    return {line[1:] for line in out.splitlines() if line.startswith("n/")}


def merged_heads(repo: str | Path, pr: int | None = None) -> dict[str, int]:
    """The last commit of each merged pull request, mapped to its number. Empty without gh."""
    gh = shutil.which("gh")
    if not gh:
        return {}
    cmd = (
        [gh, "pr", "view", str(pr)]
        if pr
        else [gh, "pr", "list", "--state", "merged", "--limit", "2000"]
    )
    out = subprocess.run(
        [*cmd, "--json", "number,headRefOid,state"], cwd=repo, capture_output=True, text=True
    )
    if out.returncode != 0:
        return {}
    data = json.loads(out.stdout)
    rows = [data] if isinstance(data, dict) else data
    return {r["headRefOid"]: r["number"] for r in rows if r.get("state") == "MERGED"}


def _in_use(path: str, opened: set[str]) -> bool:
    bases = {path.rstrip("/"), str(Path(path).resolve())}
    return any(p == b or p.startswith(b + "/") for p in opened for b in bases)


def _last_change(wt: Worktree) -> float:
    gitdir = Path(_git(wt.path, "rev-parse", "--absolute-git-dir"))
    times = [f.stat().st_mtime for f in (gitdir / "HEAD", gitdir / "logs" / "HEAD") if f.exists()]
    return max(times, default=0.0)


def verdict(
    repo: str | Path,
    wt: Worktree,
    *,
    opened: set[str] | None,
    merged: dict[str, int],
    grace_hours: float,
    now: float,
) -> tuple[bool, str]:
    """Whether to remove the worktree, and why. Checks run cheapest first."""
    if wt.locked:
        return False, "locked"
    if opened is None:
        return False, "lsof not found, can't tell whether it is open"
    if _in_use(wt.path, opened):
        return False, "open in a running process"
    recent = now - _last_change(wt) < grace_hours * 3600
    if _git(wt.path, "--no-optional-locks", "status", "--porcelain", check=False):
        return False, "uncommitted changes"
    if wt.head in merged:
        why = f"last commit of merged PR #{merged[wt.head]}"
    elif _git(
        repo, "for-each-ref", "--count=1", "--contains", wt.head, "refs/remotes", check=False
    ):
        why = "on a remote branch"
    else:
        return False, "has commits that are not on GitHub"
    if recent:
        return False, f"{why}, but changed in the last {grace_hours:g} hours"
    return True, why


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dry-run", action="store_true", help="say what would go, remove nothing")
    p.add_argument(
        "--grace-hours", type=float, default=6, help="keep worktrees changed this recently"
    )
    p.add_argument(
        "--pr", type=int, help="only the worktrees at this merged PR's last commit, no wait"
    )
    p.add_argument("--repo", default=str(ROOT), help="any checkout of the repo")
    args = p.parse_args(argv)

    repo = args.repo
    subprocess.run(["git", "-C", repo, "fetch", "--quiet", "--prune", "origin"], check=False)
    _git(repo, "worktree", "prune")
    merged = merged_heads(repo, args.pr)
    items = worktrees(repo)
    if args.pr:
        items = [wt for wt in items if wt.head in merged]
    opened = open_paths()
    now = time.time()
    removed = 0
    for wt in items:
        go, why = verdict(
            repo,
            wt,
            opened=opened,
            merged=merged,
            grace_hours=0 if args.pr else args.grace_hours,
            now=now,
        )
        if go and not args.dry_run:
            # Without --force, git itself refuses a worktree with changes or a lock.
            done = subprocess.run(
                ["git", "-C", repo, "worktree", "remove", wt.path], capture_output=True, text=True
            )
            go, why = (True, why) if done.returncode == 0 else (False, done.stderr.strip())
        removed += go
        print(f"{'remove' if go else 'keep  '}  {wt.path}  ({why})")
    verb = "would remove" if args.dry_run else "removed"
    print(f"{verb} {removed} of {len(items)} worktrees", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
