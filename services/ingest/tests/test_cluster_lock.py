"""scripts/db/cluster-lock.sh lets one caller per host do database work (decision 0119)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[3]
LOCK = ROOT / "scripts" / "db" / "cluster-lock.sh"

# Holds the lock for a moment, logging when it starts and ends.
CALLER = """set -e
. "$LOCK_SCRIPT"
echo "start $$" >> "$LOG"
sleep 0.3
echo "end $$" >> "$LOG"
"""


def test_callers_never_overlap(tmp_path: Path) -> None:
    log = tmp_path / "log"
    env = os.environ | {"TMPDIR": str(tmp_path), "LOCK_SCRIPT": str(LOCK), "LOG": str(log)}
    env.pop("KESTREL_CLUSTER_LOCK_HELD", None)
    procs = [
        subprocess.Popen(["bash", "-c", CALLER], env=env, stderr=subprocess.DEVNULL)
        for _ in range(6)
    ]
    assert [p.wait(timeout=60) for p in procs] == [0] * 6
    lines = log.read_text().split()
    events = list(zip(lines[0::2], lines[1::2], strict=True))
    assert len(events) == 12
    # Every start is followed by the same caller's end.
    for (s, pid), (e, pid2) in zip(events[0::2], events[1::2], strict=True):
        assert (s, e, pid) == ("start", "end", pid2)
    assert not (tmp_path / "kestrel-db-cluster.lock").exists()


def _env(tmp_path: Path) -> dict[str, str]:
    env = os.environ | {
        "TMPDIR": str(tmp_path),
        "LOCK_SCRIPT": str(LOCK),
        "LOG": str(tmp_path / "log"),
    }
    env.pop("KESTREL_CLUSTER_LOCK_HELD", None)
    return env


def test_old_lock_without_pid_is_cleared(tmp_path: Path) -> None:
    # An owner that died between mkdir and writing its pid (a full /tmp, decision 0475).
    lock = tmp_path / "kestrel-db-cluster.lock"
    lock.mkdir()
    (lock / "pid").write_text("")
    old = lock.stat().st_mtime - 120
    os.utime(lock, (old, old))
    proc = subprocess.run(
        ["bash", "-c", CALLER], env=_env(tmp_path), stderr=subprocess.DEVNULL, timeout=30
    )
    assert proc.returncode == 0
    assert (tmp_path / "log").read_text().split()[0] == "start"
    assert not lock.exists()


def test_fresh_lock_without_pid_is_waited_on(tmp_path: Path) -> None:
    # An owner that has just made the folder and is about to write its pid.
    lock = tmp_path / "kestrel-db-cluster.lock"
    lock.mkdir()
    proc = subprocess.Popen(["bash", "-c", CALLER], env=_env(tmp_path), stderr=subprocess.DEVNULL)
    try:
        proc.wait(timeout=3)
        raise AssertionError("the caller took a lock another owner holds")
    except subprocess.TimeoutExpired:
        pass
    finally:
        proc.kill()
        proc.wait()
    assert not (tmp_path / "log").exists()
