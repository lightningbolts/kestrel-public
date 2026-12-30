import subprocess
from pathlib import Path

from scripts.checks import file_size


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def make_repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "user.name", "test")
    (tmp_path / "small.txt").write_text("ok")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def test_small_files_pass(tmp_path: Path) -> None:
    assert file_size.oversized(make_repo(tmp_path)) == []


def test_limit_is_inclusive(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    (repo / "exact.bin").write_bytes(b"x" * file_size.LIMIT_BYTES)
    git(repo, "add", "-A")
    assert file_size.oversized(repo) == []


def test_staged_large_file_fails(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    (repo / "big.bin").write_bytes(b"x" * (file_size.LIMIT_BYTES + 1))
    git(repo, "add", "-A")
    assert [b.path for b, _ in file_size.oversized(repo)] == ["big.bin"]


def test_large_file_removed_later_still_fails_in_range(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    base = git(repo, "rev-parse", "HEAD").strip()
    (repo / "big.bin").write_bytes(b"x" * (file_size.LIMIT_BYTES + 1))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add big")
    git(repo, "rm", "-q", "big.bin")
    git(repo, "commit", "-q", "-m", "remove big")
    assert file_size.oversized(repo) == []
    assert [b.path for b, _ in file_size.oversized(repo, f"{base}..HEAD")] == ["big.bin"]
