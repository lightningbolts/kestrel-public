"""K-315 (decision 0388): infra/worker/slot.sh, the archbox's two-lane slot limiter in the repo.

Each test runs the script with its own slot and queue directory, small lanes, and a short retry,
and a fake job that reports which slot files are locked while it runs.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SLOT = ROOT / "infra" / "worker" / "slot.sh"
RUN = ROOT / "infra" / "worker" / "run.sh"
LONG, LIVE = 2, 3

# The fake job: `job.sh -m <module> [name]`. It writes "<name> start", the slot numbers it finds
# locked, then waits for <dir>/release-<name> if HOLD is set, and writes "<name> end".
JOB = """#!/usr/bin/env bash
name="${3:-job}"
locked=""
for i in $(seq 1 $((KC_LONG_SLOTS + KC_LIVE_SLOTS))); do
  exec {g}>"$KC_SLOT_PREFIX.$i"
  flock -n "$g" || locked="$locked $i"
  exec {g}>&-
done
echo "$name start$locked" >> "$OUT"
if [ -n "${HOLD:-}" ]; then
  while [ ! -e "$TESTDIR/release-$name" ]; do sleep 0.1; done
fi
echo "$name end" >> "$OUT"
"""


def _env(tmp: Path, **extra: str) -> dict[str, str]:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp),
        "KC_LONG_SLOTS": str(LONG),
        "KC_LIVE_SLOTS": str(LIVE),
        "KC_SLOT_STATE": str(tmp / "slot"),
        "KC_SLOT_PREFIX": str(tmp / "slot" / "dbslot"),
        "KC_RETRY": "1",
        "KC_WAIT": "30",
        "KESTREL_WORKER_DISABLED_FILE": str(tmp / "worker.disabled"),
        "OUT": str(tmp / "out.log"),
        "TESTDIR": str(tmp),
    }
    env.update(extra)
    return env


def _job(tmp: Path) -> str:
    path = tmp / "job.sh"
    if not path.exists():
        path.write_text(JOB)
        path.chmod(0o755)
    return str(path)


def _run(tmp: Path, module: str, name: str = "job", **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(SLOT), _job(tmp), "-m", module, name],
        env=_env(tmp, **extra),
        capture_output=True,
        text=True,
        timeout=60,
    )


def _start(tmp: Path, module: str, name: str, **extra: str) -> subprocess.Popen:
    return subprocess.Popen(
        [str(SLOT), _job(tmp), "-m", module, name],
        env=_env(tmp, **extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _out(tmp: Path) -> list[str]:
    path = tmp / "out.log"
    return path.read_text().splitlines() if path.exists() else []


def _locked(line: str) -> set[int]:
    return {int(x) for x in line.split()[2:]}


@contextmanager
def _hold(tmp: Path, slots: range) -> Iterator[None]:
    """Holds the given slot files as another job would."""
    (tmp / "slot").mkdir(parents=True, exist_ok=True)
    files = []
    try:
        for i in slots:
            f = open(tmp / "slot" / f"dbslot.{i}", "w")  # noqa: SIM115
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            files.append(f)
        yield
    finally:
        for f in files:
            f.close()


def _wait_for(check, seconds: float = 20) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.1)
    raise AssertionError("timed out")


CATCHUP = range(1, LONG + 1)
LIVE_SLOTS = range(LONG + 1, LONG + LIVE + 1)


def test_a_catch_up_key_takes_only_a_catch_up_slot(tmp_path: Path) -> None:
    for module in (
        "kestrel_ingest.backfill",
        "kestrel_ingest.maintenance",
        "kestrel_ingest.text.worker",
        "kestrel_ingest.text.listings",
        "kestrel_ml.dashboards",
    ):
        (tmp_path / "out.log").unlink(missing_ok=True)
        out = _run(tmp_path, module)
        assert out.returncode == 0, out.stderr
        [start, _end] = _out(tmp_path)
        assert len(_locked(start)) == 1 and _locked(start) <= set(CATCHUP), (module, start)


def test_a_live_key_takes_only_a_live_slot(tmp_path: Path) -> None:
    for module in ("kestrel_ingest.adapters.ut_legislature.live", "kestrel_ingest.congress.live"):
        (tmp_path / "out.log").unlink(missing_ok=True)
        out = _run(tmp_path, module)
        assert out.returncode == 0, out.stderr
        [start, _end] = _out(tmp_path)
        assert len(_locked(start)) == 1 and _locked(start) <= set(LIVE_SLOTS), (module, start)


def test_a_live_job_runs_while_the_catch_up_lane_is_full(tmp_path: Path) -> None:
    with _hold(tmp_path, CATCHUP):
        out = _run(tmp_path, "kestrel_ingest.adapters.ut_legislature.live", KC_WAIT="2")
    assert out.returncode == 0, out.stdout
    assert _out(tmp_path)[-1] == "job end"


def test_a_free_key_runs_with_no_slot(tmp_path: Path) -> None:
    for module in (
        "kestrel_ingest.alerts",
        "kestrel_ingest.reports",
        "kestrel_ingest.warm",
        "kestrel_ingest.text.requests",
        "kestrel_ingest.text.fleet",
    ):
        (tmp_path / "out.log").unlink(missing_ok=True)
        # Every slot is taken, and the free job still runs at once.
        with _hold(tmp_path, range(1, LONG + LIVE + 1)):
            out = _run(tmp_path, module, KC_WAIT="0")
        assert out.returncode == 0, out.stdout
        [start, end] = _out(tmp_path)
        assert _locked(start) == set(range(1, LONG + LIVE + 1)) and end == "job end"
        assert not list((tmp_path / "slot" / "queue-lanes").glob("*"))


def test_congress_keys_on_the_converted_subcommand(tmp_path: Path) -> None:
    """K-762: `congress.live votes` and `billstatus` are free pollers, but `votes-backfill` keeps
    its slot because slot.sh keys the module on its subcommand."""
    job = _job(tmp_path)
    env = _env(tmp_path)
    with _hold(tmp_path, range(1, LONG + LIVE + 1)):
        out = subprocess.run(
            [str(SLOT), job, "-m", "kestrel_ingest.congress.live", "votes"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    assert out.returncode == 0, out.stdout
    [start, end] = _out(tmp_path)
    assert _locked(start) == set(range(1, LONG + LIVE + 1)) and end == "votes end"
    (tmp_path / "out.log").unlink()
    out = subprocess.run(
        [str(SLOT), job, "-m", "kestrel_ingest.congress.live", "votes-backfill"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0, out.stdout
    [start, _end] = _out(tmp_path)
    assert len(_locked(start)) == 1 and _locked(start) <= set(LIVE_SLOTS)


def test_a_full_lane_waits_then_skips_with_75(tmp_path: Path) -> None:
    began = time.monotonic()
    with _hold(tmp_path, LIVE_SLOTS):
        out = _run(tmp_path, "kestrel_ingest.adapters.ut_legislature.live", KC_WAIT="2")
    assert out.returncode == 75
    assert time.monotonic() - began >= 2  # it waited in place first
    assert "kc-slot: no free live-lane database slot after 2s" in out.stdout
    assert out.stdout.rstrip().endswith("skipped")
    assert _out(tmp_path) == []  # the job never ran
    with _hold(tmp_path, CATCHUP):
        out = _run(tmp_path, "kestrel_ingest.backfill", KC_WAIT="1")
    assert out.returncode == 75 and "no free catchup-lane database slot" in out.stdout


def test_a_late_start_in_a_clock_second_still_waits_the_whole_wait(tmp_path: Path) -> None:
    """K-946: KC_WAIT counts milliseconds, so a start at x.9s waits the full x seconds."""
    fake = tmp_path / "bin"
    fake.mkdir()
    wrapper = fake / "date"
    wrapper.write_text(
        """#!/usr/bin/env bash
if [ "${1:-}" = "+%s%3N" ] || [ "${1:-}" = "+%s" ]; then
  n=$(cat "$TICKS" 2>/dev/null || echo 0)
  ms=$((10900 + n * 400))
  echo $((n + 1)) > "$TICKS"
  if [ "$1" = "+%s" ]; then echo $((ms / 1000)); else echo "$ms"; fi
  exit 0
fi
exec "$REAL_DATE" "$@"
"""
    )
    wrapper.chmod(0o755)
    env = _env(
        tmp_path,
        KC_WAIT="2",
        KC_RETRY="0",
        PATH=f"{fake}:{os.environ['PATH']}",
        TICKS=str(tmp_path / "ticks"),
        REAL_DATE=shutil.which("date") or "/usr/bin/date",
    )
    with _hold(tmp_path, LIVE_SLOTS):
        out = subprocess.run(
            [str(SLOT), _job(tmp_path), "-m", "kestrel_ingest.adapters.ut_legislature.live"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    assert out.returncode == 75, out.stdout
    # Five polls after the start: 5 x 400 ms of fake clock, the whole 2 s wait.
    assert int((tmp_path / "ticks").read_text()) - 1 >= 5
    assert "after 2s" in out.stdout


def test_a_job_that_waits_gets_the_slot_when_it_frees(tmp_path: Path) -> None:
    with _hold(tmp_path, LIVE_SLOTS):
        job = _start(tmp_path, "kestrel_ingest.adapters.ut_legislature.live", "a")
        _wait_for(lambda: any((tmp_path / "slot" / "queue-lanes").glob("*")))
        assert _out(tmp_path) == []
    stdout, _ = job.communicate(timeout=30)
    assert job.returncode == 0, stdout
    assert _out(tmp_path) == [f"a start {LONG + 1}", "a end"]
    assert not list((tmp_path / "slot" / "queue-lanes").glob("*"))  # it left the queue


def test_the_queue_gives_a_free_slot_to_the_earliest_waiter_of_its_lane(tmp_path: Path) -> None:
    queue = tmp_path / "slot" / "queue-lanes"
    # One live slot, held. "first" queues, then "second"; a catch-up waiter between them is in
    # another lane and is not ahead of either.
    one = {"KC_LIVE_SLOTS": "1", "HOLD": "1"}
    with _hold(tmp_path, range(LONG + 1, LONG + 2)), _hold(tmp_path, CATCHUP):
        first = _start(tmp_path, "kestrel_ingest.adapters.ut_legislature.live", "first", **one)
        _wait_for(lambda: len(list(queue.glob("*"))) == 1)
        time.sleep(1.1)  # queue times are in whole seconds
        other = _start(tmp_path, "kestrel_ingest.backfill", "other", **one)
        _wait_for(lambda: len(list(queue.glob("*"))) == 2)
        time.sleep(1.1)
        second = _start(tmp_path, "kestrel_ingest.adapters.sc_statehouse.live", "second", **one)
        _wait_for(lambda: len(list(queue.glob("*"))) == 3)
    # The live slot is free: "first" takes it although "second" retries just as often.
    _wait_for(lambda: any(x.startswith("first start") for x in _out(tmp_path)))
    time.sleep(2.5)
    assert not any(x.startswith("second") for x in _out(tmp_path))
    (tmp_path / "release-first").touch()
    _wait_for(lambda: any(x.startswith("second start") for x in _out(tmp_path)))
    (tmp_path / "release-second").touch()
    (tmp_path / "release-other").touch()
    for p in (first, second, other):
        p.communicate(timeout=30)
        assert p.returncode == 0
    lines = _out(tmp_path)
    live = [x for x in lines if not x.startswith("other")]
    assert [x.split()[:2] for x in live] == [
        ["first", "start"],
        ["first", "end"],
        ["second", "start"],
        ["second", "end"],
    ]


def test_the_queue_drops_an_entry_untouched_for_too_long(tmp_path: Path) -> None:
    queue = tmp_path / "slot" / "queue-lanes"
    queue.mkdir(parents=True)
    stale = queue / "kestrel_ingest.adapters.mt_legmt.live@000000000000"
    stale.write_text("1")  # waited since 1970, so it would be ahead of everyone
    old = time.time() - 601
    os.utime(stale, (old, old))
    out = _run(tmp_path, "kestrel_ingest.adapters.ut_legislature.live", KC_LIVE_SLOTS="1")
    assert out.returncode == 0, out.stdout
    assert not stale.exists()


def test_the_disabled_file_stops_a_job(tmp_path: Path) -> None:
    (tmp_path / "worker.disabled").touch()
    for module in ("kestrel_ingest.adapters.ut_legislature.live", "kestrel_ingest.alerts"):
        out = _run(tmp_path, module)
        assert out.returncode == 0
        assert "worker disabled on this host" in out.stdout
    assert _out(tmp_path) == []
    assert not (tmp_path / "slot" / "queue-lanes").exists()


def test_run_sh_stops_on_the_disabled_file_before_it_connects(tmp_path: Path) -> None:
    (tmp_path / "worker.disabled").touch()
    env = _env(tmp_path, PATH="/usr/bin:/bin", KESTREL_ENV_FILE=str(tmp_path / "missing.env"))
    # No uv on the PATH: anything past the check would fail.
    env["PATH"] = str(tmp_path / "empty") + ":/usr/bin:/bin"
    out = subprocess.run(
        [str(RUN), "python", "-m", "kestrel_ingest.alerts"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    assert "worker disabled on this host" in out.stdout


def test_the_job_keeps_its_exit_status_and_not_the_slot(tmp_path: Path) -> None:
    script = tmp_path / "fail.sh"
    script.write_text('#!/usr/bin/env bash\nls -l /proc/$$/fd > "$OUT"; exit 3\n')
    script.chmod(0o755)
    out = subprocess.run(
        [str(SLOT), str(script), "-m", "kestrel_ingest.adapters.ut_legislature.live"],
        env=_env(tmp_path),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 3
    # The job did not inherit the slot's descriptor.
    assert "dbslot" not in (tmp_path / "out.log").read_text()
