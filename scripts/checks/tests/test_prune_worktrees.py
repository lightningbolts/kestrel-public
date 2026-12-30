"""`make prune-worktrees` removes only worktrees whose work is on GitHub and that nobody is using
(scripts/dev/prune_worktrees.py, decision 0488)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from scripts.dev import prune_worktrees as pw

DAY = 86400.0


def git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True, env=env
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    main = tmp_path / "main"
    subprocess.run(["git", "clone", "-q", str(origin), str(main)], check=True, capture_output=True)
    git(main, "commit", "-q", "--allow-empty", "-m", "root")
    git(main, "push", "-q", "origin", "main")
    return main


def add(repo: Path, name: str, *, commit: bool = False, push: bool = False) -> Path:
    path = repo.parent / name
    git(repo, "worktree", "add", "-q", "-b", name, str(path), "origin/main")
    if commit:
        git(path, "commit", "-q", "--allow-empty", "-m", name)
    if push:
        git(path, "push", "-q", "origin", name)
    return path


def plan(
    repo: Path,
    *,
    merged: dict[str, int] | None = None,
    opened: set[str] | None = None,
    grace_hours: float = 6,
    now: float | None = None,
) -> dict[str, tuple[bool, str]]:
    now = time.time() + DAY if now is None else now
    return {
        Path(wt.path).name: pw.verdict(
            repo,
            wt,
            opened=set() if opened is None else opened,
            merged=merged or {},
            grace_hours=grace_hours,
            now=now,
        )
        for wt in pw.worktrees(repo)
    }


def test_removes_only_work_that_is_on_github(repo: Path) -> None:
    add(repo, "pushed", commit=True, push=True)
    squashed = add(repo, "squashed", commit=True)
    add(repo, "local", commit=True)
    add(repo, "at-main")
    merged = {git(squashed, "rev-parse", "HEAD"): 7}

    got = plan(repo, merged=merged)

    assert got["pushed"] == (True, "on a remote branch")
    assert got["squashed"] == (True, "last commit of merged PR #7")
    assert got["at-main"] == (True, "on a remote branch")
    assert got["local"] == (False, "has commits that are not on GitHub")
    assert "main" not in got, "the main checkout is never a candidate"


def test_a_commit_after_the_merged_head_keeps_the_worktree(repo: Path) -> None:
    wt = add(repo, "more", commit=True)
    merged = {git(wt, "rev-parse", "HEAD"): 7}
    git(wt, "commit", "-q", "--allow-empty", "-m", "after the merge")

    assert plan(repo, merged=merged)["more"] == (False, "has commits that are not on GitHub")


def test_changes_lock_and_open_processes_keep_it(repo: Path) -> None:
    dirty = add(repo, "dirty", push=True)
    (dirty / "new.txt").write_text("not committed\n")
    locked = add(repo, "locked", push=True)
    git(repo, "worktree", "lock", str(locked))
    busy = add(repo, "busy", push=True)

    got = plan(repo, opened={str(busy / "src" / "file.py")})

    assert got["dirty"] == (False, "uncommitted changes")
    assert got["locked"] == (False, "locked")
    assert got["busy"] == (False, "open in a running process")


def test_ignored_files_do_not_count_as_changes(repo: Path) -> None:
    wt = add(repo, "deps")
    (wt / ".gitignore").write_text("node_modules/\n")
    git(wt, "add", ".gitignore")
    git(wt, "commit", "-q", "-m", "ignore")
    git(wt, "push", "-q", "origin", "deps")
    (wt / "node_modules").mkdir()
    (wt / "node_modules" / "x.js").write_text("")

    assert plan(repo)["deps"] == (True, "on a remote branch")


def test_recent_work_waits_out_the_grace_period(repo: Path) -> None:
    add(repo, "fresh", commit=True, push=True)

    assert plan(repo, now=time.time())["fresh"][0] is False
    assert plan(repo, now=time.time(), grace_hours=0)["fresh"] == (True, "on a remote branch")


def test_status_does_not_touch_the_index(repo: Path) -> None:
    """A status that rewrote the index would reset the grace period of every worktree it checked."""
    wt = add(repo, "quiet", push=True)
    index = Path(git(wt, "rev-parse", "--absolute-git-dir")) / "index"
    old = time.time() - DAY
    os.utime(wt, (old, old))
    os.utime(index, (old, old))

    plan(repo)

    assert index.stat().st_mtime == old


def test_no_lsof_removes_nothing(repo: Path) -> None:
    wt = add(repo, "pushed", push=True)
    one = pw.worktrees(repo)[0]

    assert pw.verdict(repo, one, opened=None, merged={}, grace_hours=0, now=time.time())[0] is False
    assert wt.exists()


@pytest.mark.skipif(pw.open_paths() is None, reason="needs lsof")
def test_main_removes_and_keeps_the_branch(repo: Path) -> None:
    gone = add(repo, "gone", push=True)
    kept = add(repo, "kept", commit=True)
    proc = subprocess.Popen(["sleep", "30"], cwd=add(repo, "busy", push=True))
    try:
        pw.main(["--repo", str(repo), "--grace-hours", "0"])
    finally:
        proc.kill()

    assert not gone.exists() and kept.exists() and (repo.parent / "busy").exists()
    assert git(repo, "branch", "--list", "gone") != "", "the local branch stays"
    shutil.rmtree(kept)
