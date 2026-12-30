"""Fail on any committed file over 1 MB (AGENTS.md rule 21, spec section 12 rule 5).

Two scopes, both from git so the result matches what a push would publish:

* default: every blob in the index (tracked and staged files).
* --range BASE..HEAD: also every blob that any commit in the range adds or changes, so a large
  file added in one commit and deleted in a later one still fails.

1 MB means 1,000,000 bytes (docs/decisions/0001-k01-local-database.md).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

LIMIT_BYTES = 1_000_000


@dataclass(frozen=True)
class Blob:
    path: str
    sha: str
    where: str  # "index" or a commit sha


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def index_blobs(repo: Path) -> list[Blob]:
    blobs = []
    for line in git(repo, "ls-files", "-s", "-z").split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, sha, _stage = meta.split()
        if mode != "160000":  # skip submodules
            blobs.append(Blob(path, sha, "index"))
    return blobs


def range_blobs(repo: Path, rev_range: str) -> list[Blob]:
    blobs = []
    for commit in git(repo, "rev-list", rev_range).split():
        out = git(repo, "diff-tree", "-r", "-z", "--no-commit-id", "--root", "-m", commit)
        fields = out.split("\0")
        # Each record is ":<old mode> <new mode> <old sha> <new sha> <status>" then the path.
        for meta, path in zip(fields[0::2], fields[1::2], strict=False):
            if not meta.startswith(":"):
                continue
            _old_mode, new_mode, _old_sha, new_sha, status = meta[1:].split()
            if status != "D" and new_mode != "160000":
                blobs.append(Blob(path, new_sha, commit[:12]))
    return blobs


def sizes(repo: Path, shas: list[str]) -> dict[str, int]:
    if not shas:
        return {}
    out = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch-check=%(objectname) %(objectsize)"],
        input="\n".join(shas) + "\n",
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {sha: int(size) for sha, size in (line.split() for line in out.splitlines())}


def oversized(repo: Path, rev_range: str | None = None) -> list[tuple[Blob, int]]:
    blobs = index_blobs(repo)
    if rev_range:
        blobs += range_blobs(repo, rev_range)
    size_of = sizes(repo, sorted({b.sha for b in blobs}))
    seen: set[tuple[str, str]] = set()
    found = []
    for blob in blobs:
        if size_of[blob.sha] > LIMIT_BYTES and (blob.path, blob.sha) not in seen:
            seen.add((blob.path, blob.sha))
            found.append((blob, size_of[blob.sha]))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--range", dest="rev_range", help="also check commits in BASE..HEAD")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)

    found = oversized(args.repo, args.rev_range)
    for blob, size in found:
        print(f"FAIL file over 1 MB: {blob.path} ({size:,} bytes, in {blob.where})")
    if found:
        return 1
    print(f"file size check passed (limit {LIMIT_BYTES:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
