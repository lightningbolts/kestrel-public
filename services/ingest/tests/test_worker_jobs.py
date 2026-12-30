"""The worker server's job scripts (decisions 0043 and 0045): the job.sh allowlist, the K-03
job's steps and reruns, the all-state Open States dispatcher (scheduled-all.sh), and the
legislature-issued keys (openstates-keys.sh and the deploy step that feeds it). Every outside
command is a stub; nothing here reaches a database, Docker, or the network, and every key is
a fake."""

from __future__ import annotations

import fcntl
import os
import shlex
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[3]
JOB = ROOT / "infra" / "worker" / "job.sh"
K03 = ROOT / "infra" / "worker" / "jobs" / "k03-backfill.sh"
ALL = ROOT / "infra" / "openstates" / "scheduled-all.sh"
KEYS = ROOT / "infra" / "worker" / "openstates-keys.sh"
ARCHBOX_K03 = ROOT / "infra" / "archbox" / "k03.sh"
SCRIPTS = [JOB, K03, ALL, KEYS, ARCHBOX_K03, ROOT / "infra" / "openstates" / "scheduled-run.sh"]

# Expected scrapers per state at the pinned scrapers commit (scheduled-all.sh).
VOTES = {"ct", "ia", "ks", "ma", "md", "nm", "pr", "tx"}
# DC keeps its key on file, but robots.txt keeps it unscheduled (decision 0045). Indiana reads
# its robots.txt with its key (decision 0076).
ROBOTS_BLOCKED = {"dc"}
NOT_SCHEDULED = {"wa", "ca"} | ROBOTS_BLOCKED
# Decision 0045: state -> (GitHub secret, the variable its pinned scraper reads).
KEYED = {
    "dc": ("DC_API_KEY", "DC_API_KEY"),
    "in": ("INDIANA_API_KEY", "INDIANA_API_KEY"),
    "ny": ("NEW_YORK_API_KEY", "NEW_YORK_API_KEY"),
    "va": ("VIRGINIA_API_KEY", "VA_API_KEY"),
}
FAKE = {secret: f"test-key-{abbr}-0123" for abbr, (secret, _) in KEYED.items()}
SCHEDULED_KEYED = {abbr: v for abbr, v in KEYED.items() if abbr not in ROBOTS_BLOCKED}

# macOS has no flock(1). This stand-in locks the same way (flock(2)), in the two forms the
# scripts use: an inherited descriptor, or a file and a command to run holding it.
FLOCK_SHIM = """#!/usr/bin/env python3
import fcntl, os, sys
args = sys.argv[1:]
flags = fcntl.LOCK_EX
if args and args[0] == "-n":
    flags |= fcntl.LOCK_NB
    args = args[1:]
fd = int(args[0]) if args[0].isdigit() else os.open(args[0], os.O_RDWR | os.O_CREAT, 0o644)
try:
    fcntl.flock(fd, flags)
except BlockingIOError:
    sys.exit(1)
if len(args) > 1:  # flock FILE COMMAND...: run it holding the lock
    os.execvp(args[1], args[1:])
"""


def write_exe(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if shutil.which("flock") is None:
        write_exe(bin_dir / "flock", FLOCK_SHIM)
    return {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "KESTREL_ENV_FILE": "/dev/null",
    }


def run(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_scripts_pass_shellcheck() -> None:
    out = subprocess.run(
        ["shellcheck", *map(str, SCRIPTS)], capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stdout


# job.sh


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["k03-restart"],
        ["rm -rf /"],
        ["k03-status; id"],
        ["k03-status", "extra"],
        ["../jobs/k03-backfill.sh"],
    ],
)
def test_job_rejects_anything_not_on_the_list(args: list[str], env: dict[str, str]) -> None:
    out = run([str(JOB), *args], env)
    assert out.returncode == 2
    assert "usage: job.sh" in out.stderr


def test_job_status_before_any_run(tmp_path: Path, env: dict[str, str]) -> None:
    env |= {
        "K03_STATE_DIR": str(tmp_path / "state"),
        "K03_LOG": str(tmp_path / "k03.log"),
        "K03_REPORT_DIR": str(tmp_path / "reports"),
        "KESTREL_LOG_DIR": str(tmp_path / "logs"),
    }
    out = run([str(JOB), "k03-status"], env)
    assert out.returncode == 0, out.stderr
    assert "== status: never started" in out.stdout
    assert "== process: not running" in out.stdout
    out = run([str(JOB), "scrapers-status"], env)
    assert out.returncode == 0, out.stderr
    assert "only Oregon runs" in out.stdout


# k03-backfill.sh

DOCKER_STUB = """#!/usr/bin/env bash
echo "docker $*" >> "$CALLS"
"""
RESTORE_STUB = """#!/usr/bin/env bash
echo "restore $*" >> "$CALLS"
echo '{}' > "$OPENSTATES_DUMP_DIR/2026-11-public.pgdump.manifest.json"
"""
RUN_STUB = """#!/usr/bin/env bash
echo "run $* OS=$OS_DATABASE_URL DB=$DATABASE_URL" >> "$CALLS"
case "$*" in
  *openstates.backfill*) [ -z "${FAIL_BACKFILL:-}" ] || exit 1 ;;
  *openstates.report*) echo "# report" > "${@: -1}" ;;
esac
"""


@pytest.fixture
def k03(tmp_path: Path, env: dict[str, str]) -> Iterator[tuple[dict[str, str], Path]]:
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    worker_env = tmp_path / "worker.env"
    worker_env.write_text(
        "STAGING_DATABASE_URL=postgres://kestrel:pw@127.0.0.1:5433/openstates?sslmode=disable\n"
        "STAGING_POSTGRES_PASSWORD=pw\n"
        "KESTREL_NORMALIZER_DATABASE_URL=postgres://kestrel_normalizer:pw@db.example/kestrel\n"
        "DATABASE_URL=postgres://owner:pw@db.example/kestrel\n"
        "OS_DATABASE_URL=\n"
        "KESTREL_BOT_DOMAIN=bot.example\nSCRAPER_CONTACT_EMAIL=bot@bot.example\n"
        "R2_ACCOUNT_ID=a\nR2_ACCESS_KEY_ID=b\nR2_SECRET_ACCESS_KEY=c\nR2_BUCKET=d\n"
    )
    env |= {
        "KESTREL_ENV_FILE": str(worker_env),
        "K03_STATE_DIR": str(tmp_path / "state"),
        "K03_LOG": str(tmp_path / "k03.log"),
        "K03_REPORT_DIR": str(tmp_path / "reports"),
        "OPENSTATES_DUMP_DIR": str(tmp_path / "dump"),
        "K03_MIN_FREE_GB": "0",
        "K03_REQUIRED_TOOLS": "curl",
        "K03_DOCKER": str(write_exe(stubs / "docker", DOCKER_STUB)),
        "K03_RESTORE": str(write_exe(stubs / "restore", RESTORE_STUB)),
        "K03_RUN": str(write_exe(stubs / "run", RUN_STUB)),
        "CALLS": str(tmp_path / "calls"),
    }
    yield env, tmp_path


def calls(tmp_path: Path) -> list[str]:
    path = tmp_path / "calls"
    lines = path.read_text().splitlines() if path.exists() else []
    path.write_text("")
    return lines


def test_k03_runs_every_step_in_order(k03: tuple[dict[str, str], Path]) -> None:
    env, tmp = k03
    out = run([str(K03), "--month", "2026-11"], env)
    assert out.returncode == 0, (tmp / "k03.log").read_text()
    manifest = tmp / "dump" / "2026-11-public.pgdump.manifest.json"
    staging = "postgres://kestrel:pw@127.0.0.1:5433/openstates?sslmode=disable"
    normalizer = "postgres://kestrel_normalizer:pw@db.example/kestrel"
    steps = calls(tmp)
    assert steps[0].startswith("docker compose --env-file ")
    assert steps[0].endswith("--profile staging up -d --wait staging")
    assert steps[1] == "restore --month 2026-11"
    # History from 2024 on (decision 0034), os from staging, core as kestrel_normalizer.
    assert steps[2] == (
        f"run python -m kestrel_ingest.openstates.backfill --manifest {manifest} --since 2024"
        f" --jobs 3 --session-workers 1 --skip-done OS={staging} DB={normalizer}"
    )
    assert steps[3].startswith("run python -m kestrel_ingest.openstates.report")
    assert steps[4].endswith("--profile staging stop staging")
    assert len(steps) == 5
    assert (tmp / "state" / "k03.status").read_text().startswith("done ")
    assert (tmp / "state" / "k03-done").exists()
    assert list((tmp / "reports").glob("k03-size-report-*.md"))

    # Done is done: a second start changes nothing.
    status = (tmp / "state" / "k03.status").read_text()
    assert run([str(K03)], env).returncode == 0
    assert calls(tmp) == []
    assert (tmp / "state" / "k03.status").read_text() == status
    assert "already done" in (tmp / "k03.log").read_text()


def test_k03_failure_is_reported_and_a_rerun_skips_the_restore(
    k03: tuple[dict[str, str], Path],
) -> None:
    env, tmp = k03
    out = run([str(K03), "--month", "2026-11"], env | {"FAIL_BACKFILL": "1"})
    assert out.returncode != 0
    assert (tmp / "state" / "k03.status").read_text().startswith("failed backfill ")
    assert not (tmp / "state" / "k03-done").exists()
    assert [c.split()[0] for c in calls(tmp)] == ["docker", "restore", "run"]

    # The manifest exists, so the rerun goes straight to the backfill. With no --month it
    # takes the month from the manifest on disk.
    out = run([str(K03)], env)
    assert out.returncode == 0, (tmp / "k03.log").read_text()
    steps = calls(tmp)
    assert not any(c.startswith("restore") for c in steps)
    assert sum("openstates.backfill" in c for c in steps) == 1
    assert (tmp / "state" / "k03-done").exists()


def test_k03_relink_waits_for_the_load_then_rereads_only_unlinked_states(
    k03: tuple[dict[str, str], Path],
) -> None:
    env, tmp = k03
    # Before the load is done, --relink does nothing.
    assert run([str(K03), "--relink"], env).returncode == 0
    assert calls(tmp) == []
    assert "waits for the load" in (tmp / "k03.log").read_text()

    assert run([str(K03), "--month", "2026-11"], env).returncode == 0
    calls(tmp)
    report = list((tmp / "reports").glob("*.md"))
    out = run([str(K03), "--relink"], env)
    assert out.returncode == 0, (tmp / "k03.log").read_text()
    manifest = tmp / "dump" / "2026-11-public.pgdump.manifest.json"
    steps = calls(tmp)
    assert steps[0].endswith("--profile staging up -d --wait staging")
    assert steps[1].startswith(
        f"run python -m kestrel_ingest.openstates.backfill --manifest {manifest} --since 2024"
        " --jobs 3 --session-workers 1 --unlinked --missing-versions --missing-sponsors"
        " --misfiled-votes "
    )
    assert steps[2].endswith("--profile staging stop staging")
    assert len(steps) == 3  # no restore, no report
    assert list((tmp / "reports").glob("*.md")) == report
    assert (tmp / "state" / "k03.status").read_text().startswith("done ")


def test_k03_states_loads_only_those_then_stops_short_of_done(
    k03: tuple[dict[str, str], Path],
) -> None:
    # Decision 0086: the archbox loads named states; the report and k03-done wait for all.
    env, tmp = k03
    out = run([str(K03), "--month", "2026-11"], env | {"K03_STATES": "dc ak"})
    assert out.returncode == 0, (tmp / "k03.log").read_text()
    steps = calls(tmp)
    assert [c.split()[0] for c in steps] == ["docker", "restore", "run", "docker"]
    assert " --jobs 3 --session-workers 1 --skip-done --state dc --state ak OS=" in steps[2]
    assert steps[3].endswith("--profile staging stop staging")
    assert not (tmp / "state" / "k03-done").exists()
    assert not list((tmp / "state").glob("k03-backfill-*.done"))
    assert not list((tmp / "reports").glob("*.md"))
    assert (tmp / "state" / "k03.status").read_text().startswith("done ")

    # --force loads them again even when they succeeded from this dump.
    out = run([str(K03), "--force"], env | {"K03_STATES": "dc"})
    assert out.returncode == 0, (tmp / "k03.log").read_text()
    (load,) = [c for c in calls(tmp) if "openstates.backfill" in c]
    assert "--skip-done" not in load and "--state dc" in load


def test_k03_relink_with_states_rereads_only_those(k03: tuple[dict[str, str], Path]) -> None:
    # Decision 0422: K03_STATES narrows --relink to the states named; the four flags still pick.
    env, tmp = k03
    assert run([str(K03), "--month", "2026-11"], env).returncode == 0
    calls(tmp)
    out = run([str(K03), "--relink"], env | {"K03_STATES": "az al"})
    assert out.returncode == 0, (tmp / "k03.log").read_text()
    steps = calls(tmp)
    (relink,) = [c for c in steps if "openstates.backfill" in c]
    assert (
        " --unlinked --missing-versions --missing-sponsors --misfiled-votes"
        " --state az --state al OS=" in relink
    )
    assert "--skip-done" not in relink
    assert len(steps) == 3  # staging up, the relink, staging stop: no restore, no report
    assert (tmp / "state" / "k03.status").read_text().startswith("done ")


@pytest.mark.parametrize(
    ("states", "args"),
    [
        ("DC", []),
        ("d", []),
        ("dc;id", []),
        ("dc", ["--loaded-elsewhere"]),
        ("dc;id", ["--relink"]),
        ("", ["--relink", "--loaded-elsewhere"]),
    ],
)
def test_k03_refuses_bad_states_and_mixed_modes(
    k03: tuple[dict[str, str], Path], states: str, args: list[str]
) -> None:
    env, tmp = k03
    out = run([str(K03), *args], env | {"K03_STATES": states})
    assert out.returncode == 2
    assert calls(tmp) == []


def test_k03_loaded_elsewhere_writes_the_report_and_done_without_a_load(
    k03: tuple[dict[str, str], Path],
) -> None:
    env, tmp = k03
    # With no restored month on disk there is nothing to report on.
    out = run([str(K03), "--loaded-elsewhere", "--month", "2026-11"], env)
    assert out.returncode != 0
    assert (tmp / "state" / "k03.status").read_text().startswith("failed restore ")
    calls(tmp)

    (tmp / "dump").mkdir(exist_ok=True)
    (tmp / "dump" / "2026-11-public.pgdump.manifest.json").write_text("{}")
    out = run([str(K03), "--loaded-elsewhere"], env)
    assert out.returncode == 0, (tmp / "k03.log").read_text()
    steps = calls(tmp)
    assert not any(c.startswith("restore") or "openstates.backfill" in c for c in steps)
    assert any("openstates.report" in c for c in steps)
    assert (tmp / "state" / "k03-done").exists()
    assert list((tmp / "reports").glob("k03-size-report-*.md"))
    assert "loaded elsewhere" in (tmp / "k03.log").read_text()


def test_job_k03_stop_ends_the_load_and_its_loaders(tmp_path: Path, env: dict[str, str]) -> None:
    state = tmp_path / "state"
    state.mkdir()
    env |= {"K03_STATE_DIR": str(state), "K03_LOG": str(tmp_path / "k03.log")}
    out = run([str(JOB), "k03-stop"], env)
    assert out.returncode == 0, out.stderr
    assert "not running" in out.stdout

    # A stand-in for the job under setsid: it leads its own group, with a loader child. It is
    # started from a process that exits at once, so init reaps it, as on the worker server.
    script = f"echo $$ > {state}/k03.pid; sleep 300 & echo $! > {state}/child; wait"
    launcher = "import subprocess, sys; subprocess.Popen(sys.argv[1:], start_new_session=True)"
    subprocess.run([sys.executable, "-c", launcher, "bash", "-c", script], check=True)
    for _ in range(50):
        if (state / "child").exists() and (state / "child").read_text().strip():
            break
        time.sleep(0.1)
    child = int((state / "child").read_text())
    out = run([str(JOB), "k03-stop"], env)
    assert out.returncode == 0, out.stdout + out.stderr
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the loader child outlived k03-stop")
    assert (state / "k03.status").read_text().startswith("stopped ")
    assert "stopped by k03-stop" in (tmp_path / "k03.log").read_text()


def test_job_k03_stop_waits_for_a_loader_still_closing_its_runs(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """Decision 0136: on TERM the loader rolls back and closes its runs after the job shell has
    exited, so k03-stop waits for the whole group, not just the shell."""
    state = tmp_path / "state"
    state.mkdir()
    env |= {"K03_STATE_DIR": str(state), "K03_LOG": str(tmp_path / "k03.log")}
    loader = "trap 'sleep 2; exit 0' TERM; while :; do sleep 0.1; done"
    script = (
        f"echo $$ > {state}/k03.pid; bash -c {shlex.quote(loader)} & echo $! > {state}/child; wait"
    )
    launcher = "import subprocess, sys; subprocess.Popen(sys.argv[1:], start_new_session=True)"
    subprocess.run([sys.executable, "-c", launcher, "bash", "-c", script], check=True)
    for _ in range(50):
        if (state / "child").exists() and (state / "child").read_text().strip():
            break
        time.sleep(0.1)
    child = int((state / "child").read_text())
    time.sleep(0.3)  # let the loader install its trap
    out = run([str(JOB), "k03-stop"], env)
    assert out.returncode == 0, out.stdout + out.stderr
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)  # gone before k03-stop said it stopped


def test_job_k03_finish_waits_for_a_stop_and_runs_once(tmp_path: Path, env: dict[str, str]) -> None:
    state = tmp_path / "state"
    state.mkdir()
    env |= {"K03_STATE_DIR": str(state), "K03_LOG": str(tmp_path / "k03.log")}
    (state / "k03.pid").write_text(str(os.getpid()))  # a live process stands in for the load
    out = run([str(JOB), "k03-finish"], env)
    assert "dispatch k03-stop first" in out.stdout
    (state / "k03.pid").unlink()
    (state / "k03-done").touch()
    out = run([str(JOB), "k03-finish"], env)
    assert "already present" in out.stdout


def test_the_workflow_and_job_list_the_same_names() -> None:
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "worker-job.yml").read_text())
    options = flow[True]["workflow_dispatch"]["inputs"]["job"]["options"]
    names = next(
        line.split('"')[1].split()
        for line in JOB.read_text().splitlines()
        if line.startswith("names=")
    )
    assert sorted(options) == sorted(names)
    step = flow["jobs"]["run"]["steps"][0]["run"]
    allowed = next(
        line.strip().removesuffix(") ;;") for line in step.splitlines() if "k03-start|" in line
    )
    assert sorted(allowed.split("|")) == sorted(names)


# infra/archbox/k03.sh (decision 0086)


def test_archbox_k03_refuses_bad_input_and_reports_no_run(
    tmp_path: Path, env: dict[str, str]
) -> None:
    env |= {"K03_STATE_DIR": str(tmp_path / "state"), "KESTREL_ENV_FILE": str(tmp_path / "none")}
    assert run([str(ARCHBOX_K03)], env).returncode == 2
    assert run([str(ARCHBOX_K03), "start", "WA"], env).returncode == 2
    out = run([str(ARCHBOX_K03), "start"], env)
    assert out.returncode == 1
    assert "the owner places the worker env file" in out.stderr
    out = run([str(ARCHBOX_K03), "status"], env)
    assert out.returncode == 0, out.stderr
    assert "== status: never started" in out.stdout
    assert "== process: not running" in out.stdout
    assert "not running" in run([str(ARCHBOX_K03), "stop"], env).stdout


@pytest.mark.skipif(shutil.which("setsid") is None, reason="setsid is not installed")
def test_archbox_k03_start_runs_the_job_with_home_paths(
    k03: tuple[dict[str, str], Path],
) -> None:
    env, tmp = k03
    env |= {"K03_ANY_CHECKOUT": "1", "K03_SYNC": "0", "STAGING_PG_DIR": str(tmp / "pg")}
    out = run([str(ARCHBOX_K03), "start", "dc"], env)
    assert out.returncode == 0, out.stderr
    for _ in range(100):
        if (tmp / "state" / "k03.status").exists() and (
            (tmp / "state" / "k03.status").read_text().startswith(("done", "failed"))
        ):
            break
        time.sleep(0.1)
    assert (tmp / "state" / "k03.status").read_text().startswith("done "), (
        tmp / "k03.log"
    ).read_text()
    (load,) = [c for c in calls(tmp) if "openstates.backfill" in c]
    assert "--jobs 4 --session-workers 3 --skip-done --state dc" in load
    # Staging stays up for the full load; staging-stop ends it.
    assert not any(c.endswith("stop staging") for c in calls(tmp))


def archbox_relink(k03: tuple[dict[str, str], Path], *states: str) -> str:
    env, tmp = k03
    env |= {"K03_ANY_CHECKOUT": "1", "K03_SYNC": "0", "STAGING_PG_DIR": str(tmp / "pg")}
    (tmp / "state").mkdir(exist_ok=True)
    (tmp / "state" / "k03-done").touch()
    (tmp / "dump").mkdir(exist_ok=True)
    (tmp / "dump" / "2026-11-public.pgdump.manifest.json").write_text("{}")
    out = run([str(ARCHBOX_K03), "relink", *states], env)
    assert out.returncode == 0, out.stderr
    for _ in range(100):
        if (tmp / "state" / "k03.status").exists() and (
            (tmp / "state" / "k03.status").read_text().startswith(("done", "failed"))
        ):
            break
        time.sleep(0.1)
    log = (tmp / "k03.log").read_text()
    assert (tmp / "state" / "k03.status").read_text().startswith("done "), log
    assert "relink done" in log
    (relink,) = [c for c in calls(tmp) if "openstates.backfill" in c]
    return relink


@pytest.mark.skipif(shutil.which("setsid") is None, reason="setsid is not installed")
def test_archbox_k03_relink_named_states(k03: tuple[dict[str, str], Path]) -> None:
    # Decision 0422: the archbox refills sponsors (and the rest) for the states named only.
    relink = archbox_relink(k03, "az", "al")
    assert (
        " --jobs 4 --session-workers 3 --unlinked --missing-versions --missing-sponsors"
        " --misfiled-votes --state az --state al OS=" in relink
    )


@pytest.mark.skipif(shutil.which("setsid") is None, reason="setsid is not installed")
def test_archbox_k03_relink_every_state(k03: tuple[dict[str, str], Path]) -> None:
    relink = archbox_relink(k03)
    assert " --unlinked --missing-versions --missing-sponsors --misfiled-votes OS=" in relink
    assert "--state" not in relink


def test_archbox_k03_relink_refuses_bad_states(tmp_path: Path, env: dict[str, str]) -> None:
    env |= {"K03_STATE_DIR": str(tmp_path / "state"), "KESTREL_ENV_FILE": str(tmp_path / "none")}
    assert run([str(ARCHBOX_K03), "relink", "AZ"], env).returncode == 2
    out = run([str(ARCHBOX_K03), "relink", "az"], env)
    assert out.returncode == 1
    assert "the owner places the worker env file" in out.stderr


def test_job_relink_and_people_jobs(tmp_path: Path, env: dict[str, str]) -> None:
    env |= {
        "K03_STATE_DIR": str(tmp_path / "state"),
        "K03_LOG": str(tmp_path / "k03.log"),
        "KESTREL_LOG_DIR": str(tmp_path / "logs"),
        "PEOPLE_LOCK": str(tmp_path / "people.lock"),
    }
    out = run([str(JOB), "k03-relink"], env)
    assert out.returncode == 0, out.stderr
    assert "k03-done is absent" in out.stdout
    out = run([str(JOB), "people-status"], env)
    assert out.returncode == 0, out.stderr
    assert "== people load: not running" in out.stdout
    # While another run holds the lock, a start says so and starts nothing.
    with open(tmp_path / "people.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert "people load: running" in run([str(JOB), "people-status"], env).stdout


def test_the_workflow_cron_and_job_agree_on_the_orders_read(
    tmp_path: Path, env: dict[str, str]
) -> None:
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "worker-job.yml").read_text())
    options = flow[True]["workflow_dispatch"]["inputs"]["job"]["options"]
    assert {"orders-start", "orders-status"} <= set(options)
    cron = (ROOT / "infra" / "cron" / "crontab").read_text()
    line = next(
        x for x in cron.splitlines() if "kestrel_ingest.orders" in x and not x.startswith("#")
    )
    assert "flock -n /tmp/kestrel-orders.lock " in line
    assert 'orders_lock="${ORDERS_LOCK:-/tmp/kestrel-orders.lock}"' in JOB.read_text()
    env |= {"KESTREL_LOG_DIR": str(tmp_path / "logs"), "ORDERS_LOCK": str(tmp_path / "o.lock")}
    out = run([str(JOB), "orders-status"], env)
    assert out.returncode == 0, out.stderr
    assert "== orders read: not running" in out.stdout
    with open(tmp_path / "o.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert "orders read: running" in run([str(JOB), "orders-status"], env).stdout


def test_the_workflow_cron_and_job_agree_on_the_fiscal_note_read(
    tmp_path: Path, env: dict[str, str]
) -> None:
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "worker-job.yml").read_text())
    options = flow[True]["workflow_dispatch"]["inputs"]["job"]["options"]
    assert {"fiscal-start", "fiscal-status"} <= set(options)
    cron = (ROOT / "infra" / "cron" / "crontab").read_text()
    line = next(
        x for x in cron.splitlines() if "kestrel_ingest.fiscal.live" in x and not x.startswith("#")
    )
    assert "flock -n /tmp/kestrel-fiscal.lock " in line
    text = JOB.read_text()
    assert 'fiscal_lock="${FISCAL_LOCK:-/tmp/kestrel-fiscal.lock}"' in text
    assert "python -m kestrel_ingest.fiscal.live --pdf-limit 10000" in text
    env |= {"KESTREL_LOG_DIR": str(tmp_path / "logs"), "FISCAL_LOCK": str(tmp_path / "f.lock")}
    out = run([str(JOB), "fiscal-status"], env)
    assert out.returncode == 0, out.stderr
    assert "== fiscal note read: not running" in out.stdout
    with open(tmp_path / "f.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert "fiscal note read: running" in run([str(JOB), "fiscal-status"], env).stdout


def test_the_workflow_cron_and_job_agree_on_the_people_load() -> None:
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "worker-job.yml").read_text())
    options = flow[True]["workflow_dispatch"]["inputs"]["job"]["options"]
    for name in (
        "k03-relink",
        "people-start",
        "people-status",
        "text-backfill",
        "text-sections",
        "text-retry-dead",
    ):
        assert name in options
        assert name in JOB.read_text()
    run_step = next(s for s in flow["jobs"]["run"]["steps"] if "run" in s)["run"]
    allowed = next(x for x in run_step.splitlines() if x.strip().endswith(") ;;"))
    assert set(allowed.strip().removesuffix(") ;;").split("|")) == set(options)
    assert '"$root/infra/worker/run.sh" python -m kestrel_ingest.text.backfill' in JOB.read_text()
    cron = (ROOT / "infra" / "cron" / "crontab").read_text()
    line = next(x for x in cron.splitlines() if "people-all" in x and not x.startswith("#"))
    assert "flock -n /tmp/kestrel-people.lock " in line
    assert 'people_lock="${PEOPLE_LOCK:-/tmp/kestrel-people.lock}"' in JOB.read_text()


def test_k03_refuses_a_staging_url_that_is_not_the_local_container(
    k03: tuple[dict[str, str], Path],
) -> None:
    env, tmp = k03
    worker_env = Path(env["KESTREL_ENV_FILE"])
    worker_env.write_text(
        worker_env.read_text().replace("127.0.0.1:5433/openstates", "db.example:5432/postgres")
    )
    assert run([str(K03), "--month", "2026-11"], env).returncode != 0
    assert (tmp / "state" / "k03.status").read_text().startswith("failed preflight ")
    assert calls(tmp) == []


# scheduled-all.sh

RUNNER_STUB = """#!/usr/bin/env bash
abbr="$1"; shift
echo "$abbr $*" >> "$CALLS"
if [ "$abbr" != or ]; then
  mkdir "$RUNNING/$abbr"
  ls "$RUNNING" | wc -l >> "$PEAK"
fi
sleep "${STUB_SLEEP:-0.1}"
[ "$abbr" = or ] || rmdir "$RUNNING/$abbr"
echo "$abbr" >> "$ENDS"
"""


@pytest.fixture
def dispatch(tmp_path: Path, env: dict[str, str]) -> tuple[dict[str, str], Path]:
    for d in ("scrape", "running", "logs"):
        (tmp_path / d).mkdir()
    env |= {
        "OPENSTATES_SCHEDULED_RUN": str(write_exe(tmp_path / "runner", RUNNER_STUB)),
        "OPENSTATES_SCRAPE_DIR": str(tmp_path / "scrape"),
        "OPENSTATES_K03_DONE": str(tmp_path / "k03-done"),
        "KESTREL_LOG_DIR": str(tmp_path / "logs"),
        "CALLS": str(tmp_path / "calls"),
        "RUNNING": str(tmp_path / "running"),
        "PEAK": str(tmp_path / "peak"),
        "ENDS": str(tmp_path / "ends"),
        "OPENSTATES_KEYS_FILE": str(tmp_path / "openstates-keys.env"),  # absent unless written
    }
    return env, tmp_path


def pass_and_wait(env: dict[str, str], tmp: Path, expected: int) -> list[str]:
    for name in ("calls", "ends", "peak"):
        (tmp / name).write_text("")
    out = run([str(ALL)], env)
    assert out.returncode == 0, out.stderr
    (tmp / "pass-out").write_text(out.stdout)
    deadline = time.monotonic() + 60
    while len((tmp / "ends").read_text().split()) < expected:
        assert time.monotonic() < deadline, (tmp / "calls").read_text()
        time.sleep(0.05)
    time.sleep(0.2)  # nothing more may start
    return (tmp / "calls").read_text().splitlines()


def peak(tmp: Path) -> int:
    return max((int(n) for n in (tmp / "peak").read_text().split()), default=0)


def test_only_oregon_runs_before_k03_is_done(dispatch: tuple[dict[str, str], Path]) -> None:
    env, tmp = dispatch
    assert pass_and_wait(env, tmp, 1) == ["or bills votes"]
    assert (tmp / "logs" / "openstates-or.log").exists()


@pytest.mark.parametrize("cap", [1, 2])
def test_every_state_but_washington_runs_under_the_cap(
    dispatch: tuple[dict[str, str], Path], cap: int
) -> None:
    env, tmp = dispatch
    (tmp / "k03-done").touch()
    env |= {"OPENSTATES_MAX_PARALLEL": str(cap)}
    lines = pass_and_wait(env, tmp, 46)
    runs = {line.split()[0]: line.split()[1:] for line in lines}
    # 44 states, Puerto Rico, and Oregon, once each. No keys file: the keyed states skip.
    assert len(lines) == len(runs) == 46
    assert not (NOT_SCHEDULED | set(KEYED)) & set(runs)
    out = (tmp / "pass-out").read_text()
    for abbr in SCHEDULED_KEYED:
        assert f"openstates {abbr}: skipped: no key" in out
    for abbr in ROBOTS_BLOCKED:
        assert f"openstates {abbr}:" not in out
    for abbr, scrapers in runs.items():
        if abbr in VOTES or abbr == "or":
            assert scrapers == ["bills", "votes"]
        else:
            assert scrapers == ["bills"]
    assert peak(tmp) == cap
    assert not (tmp / "scrape" / ".all-cursor").exists()


def test_busy_slots_stop_the_pass_and_the_next_one_resumes(
    dispatch: tuple[dict[str, str], Path],
) -> None:
    env, tmp = dispatch
    (tmp / "k03-done").touch()
    env |= {"OPENSTATES_MAX_PARALLEL": "1", "OPENSTATES_SLOT_WAIT": "0"}
    with open(tmp / "scrape" / ".slot-0", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)  # a long scrape from an earlier pass
        assert pass_and_wait(env, tmp, 1) == ["or bills votes"]
    assert (tmp / "scrape" / ".all-cursor").read_text().strip() == "al"
    (tmp / "scrape" / ".all-cursor").write_text("tx\n")
    env |= {"OPENSTATES_SLOT_WAIT": "30"}
    lines = pass_and_wait(env, tmp, 46)
    # Oregon starts at once, outside the cap; the others go one at a time from Texas on.
    order = [line.split()[0] for line in lines if not line.startswith("or ")]
    assert order[:3] == ["tx", "ut", "vt"]
    assert order[6:8] == ["pr", "al"]  # then round to the start of the list


def test_the_scraper_image_has_the_programs_scrapers_call() -> None:
    """Decision 0043: New Mexico reads an Access database with mdb-export, and the PDF bills
    and roll calls of a dozen states go through pdftotext or pdftohtml. The image installs
    them, and its build fails when one is missing."""
    dockerfile = (ROOT / "infra" / "openstates" / "Dockerfile").read_text()
    assert "mdbtools poppler-utils" in dockerfile
    assert "command -v mdb-export pdftotext pdftohtml" in dockerfile


# Keyed states (decision 0045)


def test_keyed_states_run_only_with_their_key(dispatch: tuple[dict[str, str], Path]) -> None:
    env, tmp = dispatch
    (tmp / "k03-done").touch()
    # DC and Virginia have keys; Indiana's line is empty; New York's is missing.
    (tmp / "openstates-keys.env").write_text(
        "DC_API_KEY=test-key-dc\nINDIANA_API_KEY=\nVA_API_KEY=test-key-va\n"
    )
    lines = pass_and_wait(env, tmp, 47)
    runs = {line.split()[0]: line.split()[1:] for line in lines}
    assert len(runs) == 47
    assert runs["va"] == ["bills"]
    assert "ny" not in runs
    # DC's key is on file, but robots.txt disallows every path, so it never runs (0045).
    assert not ROBOTS_BLOCKED & set(runs)
    out = (tmp / "pass-out").read_text()
    assert "openstates ny: skipped: no key (NEW_YORK_API_KEY" in out
    assert "openstates in: skipped: no key (INDIANA_API_KEY" in out
    assert "openstates va: skipped" not in out
    assert "test-key" not in out
    for log in (tmp / "logs").iterdir():
        assert "test-key" not in log.read_text()

    # With every key, New York and Virginia run the bills scraper (their bills carry the votes),
    # Indiana too, and DC still does not.
    (tmp / "openstates-keys.env").write_text(
        "".join(f"{var}=test-key-{abbr}\n" for abbr, (_, var) in KEYED.items())
    )
    runs = {line.split()[0]: line.split()[1:] for line in pass_and_wait(env, tmp, 49)}
    assert len(runs) == 49
    assert all(runs[abbr] == ["bills"] for abbr in SCHEDULED_KEYED)
    assert not ROBOTS_BLOCKED & set(runs)


def test_the_dispatcher_and_the_keys_script_agree_on_the_variables() -> None:
    """One table, three places: the dispatcher's key_var, job.sh's presence list, and the
    keys script's secret-to-variable map."""
    dispatcher, job, keys = ALL.read_text(), JOB.read_text(), KEYS.read_text()
    for abbr, (secret, var) in KEYED.items():
        # The keys script stores all four, so DC can start once robots.txt allows.
        assert f"    {secret}) echo {var} ;;" in keys
        if abbr in ROBOTS_BLOCKED:
            assert f"    {abbr}) echo" not in dispatcher
            assert f'"{abbr} bills' not in dispatcher
            assert f"{abbr}: not scheduled" in job
        else:
            assert f"    {abbr}) echo {var} ;;" in dispatcher
            assert f"{abbr}:{var}" in job


def write_keys(
    stdin: str, keys_file: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(KEYS)],
        input=stdin,
        env=env | {"OPENSTATES_KEYS_FILE": str(keys_file)},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_keys_file_holds_only_present_keys_under_the_scraper_names(
    tmp_path: Path, env: dict[str, str]
) -> None:
    keys_file = tmp_path / "openstates-keys.env"
    stdin = (
        f"DC_API_KEY={FAKE['DC_API_KEY']}\n"
        "INDIANA_API_KEY=\n"  # Indiana has not replied yet: no secret
        f"NEW_YORK_API_KEY={FAKE['NEW_YORK_API_KEY']}\n"
        f"VIRGINIA_API_KEY={FAKE['VIRGINIA_API_KEY']}\n"
    )
    out = write_keys(stdin, keys_file, env)
    assert out.returncode == 0, out.stderr
    assert keys_file.read_text().splitlines() == [
        f"DC_API_KEY={FAKE['DC_API_KEY']}",
        f"NEW_YORK_API_KEY={FAKE['NEW_YORK_API_KEY']}",
        f"VA_API_KEY={FAKE['VIRGINIA_API_KEY']}",  # the Virginia scraper reads VA_API_KEY
    ]
    assert stat.S_IMODE(keys_file.stat().st_mode) == 0o600
    assert "INDIANA_API_KEY is not set" in out.stdout
    assert "test-key" not in out.stdout + out.stderr

    # A secret removed later takes its key out of the file, and a loose file mode is tightened.
    keys_file.chmod(0o644)
    out = write_keys(f"DC_API_KEY={FAKE['DC_API_KEY']}\nNEW_YORK_API_KEY=\n", keys_file, env)
    assert out.returncode == 0, out.stderr
    assert keys_file.read_text() == f"DC_API_KEY={FAKE['DC_API_KEY']}\n"
    assert stat.S_IMODE(keys_file.stat().st_mode) == 0o600

    # No secrets at all: an empty file, so every keyed state skips.
    assert write_keys("", keys_file, env).returncode == 0
    assert keys_file.read_text() == ""


def test_the_keys_script_never_prints_or_writes_a_bad_line(
    tmp_path: Path, env: dict[str, str]
) -> None:
    keys_file = tmp_path / "openstates-keys.env"
    stdin = (
        "test-key-no-name\n"  # a bare value
        "OTHER_SECRET=test-key-other\n"  # not one of the four
        "DC_API_KEY=test-key with space\n"
        "NEW_YORK_API_KEY=test-key-$(id)\n"  # Docker would expand it
        f"VIRGINIA_API_KEY={FAKE['VIRGINIA_API_KEY']}"  # no final newline
    )
    out = write_keys(stdin, keys_file, env)
    assert out.returncode == 0, out.stderr
    assert keys_file.read_text() == f"VA_API_KEY={FAKE['VIRGINIA_API_KEY']}\n"
    assert "test-key" not in out.stdout + out.stderr
    assert "DC_API_KEY has characters" in out.stderr


def test_the_keys_script_reports_a_file_it_cannot_create(
    tmp_path: Path, env: dict[str, str]
) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)  # a directory the deploy user may only read
    try:
        out = write_keys(f"DC_API_KEY={FAKE['DC_API_KEY']}\n", locked / "keys.env", env)
    finally:
        locked.chmod(0o700)
    assert out.returncode == 3
    assert "cannot write" in out.stderr and "must belong to" in out.stderr
    assert "test-key" not in out.stdout + out.stderr
    assert not (locked / "keys.env").exists()


# Stands in for ssh: records its arguments, then runs the remote command in this checkout with
# ssh's stdin.
SSH_STUB = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$SSH_ARGS"
remote="${@: -1}"
exec bash -c "${remote//\/srv\/kestrel/$KESTREL_ROOT}"
"""


def run_deploy_keys_step(
    tmp_path: Path, env: dict[str, str], secrets: dict[str, str], keys_file: Path
) -> subprocess.CompletedProcess[str]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    steps = workflow["jobs"]["worker"]["steps"]
    (step,) = [s for s in steps if s.get("name") == "Write the Open States keys"]
    for secret, _ in KEYED.values():
        assert step["env"][secret] == f"${{{{ secrets.{secret} }}}}"
    write_exe(Path(env["PATH"].split(":")[0]) / "ssh", SSH_STUB)
    return subprocess.run(
        ["bash", "-e", "-c", str(step["run"])],  # the shell Actions runs a step with
        cwd=tmp_path,
        env=env
        | secrets
        | {
            "HOST": "worker.example",
            "USER_NAME": "kestrel",
            "KESTREL_ROOT": str(ROOT),
            "SSH_ARGS": str(tmp_path / "ssh-args"),
            "OPENSTATES_KEYS_FILE": str(keys_file),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        },
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize("missing", [set(), {"INDIANA_API_KEY"}, set(FAKE)])
def test_the_deploy_step_sends_keys_on_stdin_and_logs_no_value(
    tmp_path: Path, env: dict[str, str], missing: set[str]
) -> None:
    keys_file = tmp_path / "openstates-keys.env"
    secrets = {name: ("" if name in missing else value) for name, value in FAKE.items()}
    out = run_deploy_keys_step(tmp_path, env, secrets, keys_file)
    assert out.returncode == 0, out.stdout + out.stderr
    expected = [f"{var}={FAKE[secret]}" for secret, var in KEYED.values() if secret not in missing]
    assert keys_file.read_text().splitlines() == expected
    # No value on ssh's command line (which `ps` shows), in the step's output, or the summary.
    summary = (tmp_path / "summary.md").read_text()
    logged = (tmp_path / "ssh-args").read_text() + out.stdout + out.stderr + summary
    assert "test-key" not in logged
    assert "openstates-keys: wrote" in summary
    assert not (tmp_path / "keys.txt").exists()


def test_the_deploy_step_warns_when_the_file_cannot_be_written(
    tmp_path: Path, env: dict[str, str]
) -> None:
    locked = tmp_path / "etc-kestrel"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        out = run_deploy_keys_step(tmp_path, env, FAKE, locked / "keys.env")
    finally:
        locked.chmod(0o700)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "::warning::" in out.stdout
    assert "test-key" not in out.stdout + out.stderr


def test_only_the_scraper_container_gets_the_keys_file() -> None:
    compose = yaml.safe_load((ROOT / "infra" / "docker-compose.worker.yml").read_text())
    services = compose["services"]
    assert services["openstates-scraper"]["env_file"] == [
        {"path": "${OPENSTATES_KEYS_FILE:-/var/lib/kestrel/openstates-keys.env}", "required": False}
    ]
    assert [name for name, svc in services.items() if "env_file" in svc] == ["openstates-scraper"]
    # Kestrel's own commands load worker.env only, never the keys file.
    for path in (ROOT / "infra" / "worker" / "run.sh", ROOT / "infra" / "cron" / "crontab"):
        assert "openstates-keys" not in path.read_text()


def test_job_status_lists_key_presence_by_name_only(tmp_path: Path, env: dict[str, str]) -> None:
    keys_file = tmp_path / "openstates-keys.env"
    keys_file.write_text(f"NEW_YORK_API_KEY={FAKE['NEW_YORK_API_KEY']}\nDC_API_KEY=\n")
    env |= {
        "K03_STATE_DIR": str(tmp_path / "state"),
        "KESTREL_LOG_DIR": str(tmp_path / "logs"),
        "OPENSTATES_KEYS_FILE": str(keys_file),
    }
    out = run([str(JOB), "scrapers-status"], env)
    assert out.returncode == 0, out.stderr
    assert "ny: NEW_YORK_API_KEY present" in out.stdout
    assert "dc: not scheduled" in out.stdout
    assert "in: INDIANA_API_KEY missing" in out.stdout
    assert "va: VA_API_KEY missing" in out.stdout
    assert "test-key" not in out.stdout + out.stderr


def test_the_new_york_patch_drops_full_listings_and_applies_in_the_image_only() -> None:
    """Decision 0045: from 2026-12-01 the Open Legislation API rejects full=true on bill
    listings. The patch removes both uses in the pinned New York scraper and touches only
    scrapers/ny/, and the image applies it with no fuzz, so a moved upstream line fails the
    build instead of patching the wrong place."""
    patches = sorted((ROOT / "infra" / "openstates" / "patches").glob("*.patch"))
    assert [p.name for p in patches] == [
        "mi-senate-vote-names.patch",
        "mi-unnamed-house-voters.patch",
        "ny-2027-session.patch",
        "ny-listings-without-full.patch",
    ]
    ny = next(p for p in patches if p.name == "ny-listings-without-full.patch")
    lines = ny.read_text().splitlines()
    files = [line.split()[-1] for line in lines if line.startswith("+++ ")]
    assert files == ["b/scrapers/ny/__init__.py", "b/scrapers/ny/bills.py"]
    removed = [line for line in lines if line.startswith("-") and not line.startswith("---")]
    added = [line for line in lines if line.startswith("+") and not line.startswith("+++")]
    assert any("full=True" in line for line in removed)
    assert any("full = True" in line for line in removed)
    for line in added:
        assert "full=True" not in line and "full = True" not in line
        assert "fullBill" not in line
    dockerfile = (ROOT / "infra" / "openstates" / "Dockerfile").read_text()
    assert "COPY patches/ /opt/kestrel/patches/" in dockerfile
    assert "patch -p1 --forward --fuzz=0" in dockerfile


def test_the_new_york_patch_adds_the_2027_biennium() -> None:
    """Decision 0045: New York's session discovery lists 2027 once the Senate has a 2027 bill,
    and Open States rejects a run that discovers a session missing from the metadata. The
    patch adds 2027-2028 with scraped name 2027, keeps 2025-2026 active through January 2027,
    and touches only scrapers/ny/__init__.py."""
    text = (ROOT / "infra" / "openstates" / "patches" / "ny-2027-session.patch").read_text()
    lines = text.splitlines()
    assert [line.split()[-1] for line in lines if line.startswith("+++ ")] == [
        "b/scrapers/ny/__init__.py"
    ]
    added = "\n".join(
        line[1:] for line in lines if line.startswith("+") and not line.startswith("+++")
    )
    removed = [line for line in lines if line.startswith("-") and not line.startswith("---")]
    assert removed == ['-            "active": True,']
    assert '"_scraped_name": "2027"' in added and '"identifier": "2027-2028"' in added
    assert '"active": datetime.now() < datetime(2027, 2, 1),' in added
    assert '"active": datetime.now() >= datetime(2027, 1, 1),' in added


def load_wrapper(monkeypatch: pytest.MonkeyPatch) -> tuple[object, list[dict[str, object]]]:
    """Loads infra/openstates/kestrel_os_update.py with a stand-in `requests`, so no request
    leaves the test (rule 14). The wrapper imports Open States only inside main()."""
    import importlib.util
    import sys
    import types

    calls: list[dict[str, object]] = []
    fake = types.ModuleType("requests")

    class RequestException(Exception):
        pass

    class Response:
        status_code = 404
        text = ""

    class Session:
        def request(self, method: str, url: str, *args: object, **kwargs: object) -> Response:
            calls.append({"method": method, "url": url, **kwargs})
            return Response()

    fake.RequestException = RequestException  # type: ignore[attr-defined]
    fake.Session = Session  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "requests", fake)
    path = ROOT / "infra" / "openstates" / "kestrel_os_update.py"
    spec = importlib.util.spec_from_file_location("kestrel_os_update_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, calls


@pytest.mark.parametrize("verify_tls", [True, False])
def test_keyed_state_runs_verify_tls_on_every_request(
    monkeypatch: pytest.MonkeyPatch, verify_tls: bool
) -> None:
    """Decision 0045: the pinned DC, New York, and Virginia scrapers pass verify=False, and the
    Virginia and DC requests carry the legislature's key. A keyed state's run verifies TLS on
    every request, the robots.txt read included; other states keep the scraper's setting."""
    module, calls = load_wrapper(monkeypatch)
    assert module.KEYED_STATES == {"dc", "in", "ny", "va"}  # type: ignore[attr-defined]
    rules = module.Rules("Kestrel/test", set(), 0, verify_tls=verify_tls)  # type: ignore[attr-defined]
    rules.wait = lambda host: None
    module.install(rules)  # type: ignore[attr-defined]
    session = module.requests.Session()  # type: ignore[attr-defined]
    session.request("GET", "https://lis.virginia.gov/Legislation/api/x", verify=False)
    robots, page = calls
    assert robots["url"] == "https://lis.virginia.gov/robots.txt"
    assert page["verify"] is (True if verify_tls else False)
    assert robots.get("verify") is (True if verify_tls else None)


@pytest.mark.parametrize("state", ["in", "ny"])
@pytest.mark.parametrize("verify", [True, False])
def test_indiana_reads_robots_txt_with_its_key(
    monkeypatch: pytest.MonkeyPatch, state: str, verify: bool
) -> None:
    """Decision 0076: api.iga.in.gov answers robots.txt with 403 without the key, so an Indiana
    run sends the key on that read, over verified TLS. No other state, host, or unverified run
    sends it."""
    module, calls = load_wrapper(monkeypatch)
    monkeypatch.setenv("INDIANA_API_KEY", "test-key-in-0123")
    headers = module.robots_headers(state)  # type: ignore[attr-defined]
    expected = {"api.iga.in.gov": {"x-api-key": "test-key-in-0123"}} if state == "in" else {}
    assert headers == expected
    rules = module.Rules(  # type: ignore[attr-defined]
        "Kestrel/test", set(), 0, verify_tls=verify, robots_headers=headers
    )
    rules.wait = lambda host: None
    module.install(rules)  # type: ignore[attr-defined]
    session = module.requests.Session()  # type: ignore[attr-defined]
    session.request("GET", "https://api.iga.in.gov/2025/bills")
    session.request("GET", "https://iga.in.gov/pdf-documents/x.pdf")
    sent = {
        c["url"]: c["headers"].get("x-api-key")  # type: ignore[attr-defined]
        for c in calls
        if str(c["url"]).endswith("/robots.txt")
    }
    key = "test-key-in-0123" if verify and state == "in" else None
    assert sent == {"https://api.iga.in.gov/robots.txt": key, "https://iga.in.gov/robots.txt": None}
    # The keyed read never follows a redirect; the others keep following them.
    follows = {
        c["url"]: c["allow_redirects"] for c in calls if str(c["url"]).endswith("/robots.txt")
    }
    assert follows["https://api.iga.in.gov/robots.txt"] is (key is None)
    assert follows["https://iga.in.gov/robots.txt"] is True


def test_a_keyed_robots_read_that_redirects_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Decision 0076: a redirect on the keyed read is refused, not followed with the key."""
    module, calls = load_wrapper(monkeypatch)
    moved = type("Moved", (), {"status_code": 301, "text": ""})
    session_class = module.requests.Session  # type: ignore[attr-defined]
    monkeypatch.setattr(session_class, "request", lambda self, m, url, *a, **kw: moved())
    rules = module.Rules(  # type: ignore[attr-defined]
        "Kestrel/test",
        set(),
        0,
        verify_tls=True,
        robots_headers={"api.iga.in.gov": {"x-api-key": "test-key-in-0123"}},
    )
    rules.wait = lambda host: None
    module.install(rules)  # type: ignore[attr-defined]
    with pytest.raises(module.RobotsDisallowed, match="redirected"):  # type: ignore[attr-defined]
        session_class().request("GET", "https://api.iga.in.gov/2025/bills")


def test_census_population_job(tmp_path: Path, env: dict[str, str]) -> None:
    """The K-77 load runs only by name, under its own lock, and loads the 120th Congress plan
    before it counts (decisions 0084 and 0085)."""
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "worker-job.yml").read_text())
    options = flow[True]["workflow_dispatch"]["inputs"]["job"]["options"]
    assert {"census-population-start", "census-population-status"} <= set(options)
    text = JOB.read_text()
    assert "python -m kestrel_ingest.backfill census-population" in text
    assert text.index("tiger-cd --year 2026 --congress 120") < text.index(
        "kestrel_ingest.backfill census-population'"
    )
    env |= {"KESTREL_LOG_DIR": str(tmp_path / "logs"), "CENSUS_LOCK": str(tmp_path / "c.lock")}
    out = run([str(JOB), "census-population-status"], env)
    assert out.returncode == 0, out.stderr
    assert "== census population load: not running" in out.stdout
    with open(tmp_path / "c.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        out = run([str(JOB), "census-population-status"], env)
        assert "census population load: running" in out.stdout


def test_the_workflow_cron_and_job_agree_on_the_legislators_load(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """K-92: the congress-legislators import runs daily from cron and by name, under one lock
    (decision 0109)."""
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "worker-job.yml").read_text())
    options = flow[True]["workflow_dispatch"]["inputs"]["job"]["options"]
    assert {"legislators-start", "legislators-status"} <= set(options)
    text = JOB.read_text()
    assert '"$root/infra/worker/run.sh" python -m kestrel_ingest.backfill legislators)' in text
    assert 'legislators_lock="${LEGISLATORS_LOCK:-/tmp/kestrel-legislators.lock}"' in text
    cron = (ROOT / "infra" / "cron" / "crontab").read_text()
    line = next(
        x
        for x in cron.splitlines()
        if x.endswith("backfill legislators >> /var/log/kestrel/legislators.log 2>&1")
        and not x.startswith("#")
    )
    assert line.split()[2:5] == ["*", "*", "*"]  # daily
    assert "flock -n /tmp/kestrel-legislators.lock " in line
    env |= {"KESTREL_LOG_DIR": str(tmp_path / "logs"), "LEGISLATORS_LOCK": str(tmp_path / "l.lock")}
    out = run([str(JOB), "legislators-status"], env)
    assert out.returncode == 0, out.stderr
    assert "== legislators load: not running" in out.stdout
    with open(tmp_path / "l.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        out = run([str(JOB), "legislators-status"], env)
        assert "legislators load: running" in out.stdout


# --- K-488: the Arizona legservice login (decision 0540) ----------------------------------------

AZ_FAKE = {"ARIZONA_API_USER": "test-user", "ARIZONA_API_PASSWORD": "not-a-real-password a$#!=b"}


def test_the_arizona_login_is_written_base64_and_never_printed(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """A password may hold any character (here a space, $ and #, which Docker's env file would
    mangle), so both values go in base64 under NAME_B64, the names the adapter reads."""
    import base64

    keys_file = tmp_path / "openstates-keys.env"
    stdin = "".join(f"{k}={v}\n" for k, v in AZ_FAKE.items())
    out = write_keys(stdin, keys_file, env)
    assert out.returncode == 0, out.stderr
    b64 = {k: base64.b64encode(v.encode()).decode() for k, v in AZ_FAKE.items()}
    assert keys_file.read_text().splitlines() == [
        f"ARIZONA_API_USER_B64={b64['ARIZONA_API_USER']}",
        f"ARIZONA_API_PASSWORD_B64={b64['ARIZONA_API_PASSWORD']}",
    ]
    assert "not-a-real-password" not in out.stdout + out.stderr
    # Only one of the two: the adapter skips Arizona (it needs both).
    out = write_keys("ARIZONA_API_USER=test-user\nARIZONA_API_PASSWORD=\n", keys_file, env)
    assert "ARIZONA_API_PASSWORD is not set" in out.stdout


def test_the_deploy_step_sends_the_arizona_login_on_stdin(
    tmp_path: Path, env: dict[str, str]
) -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    for job in ("worker", "archbox-keys"):
        steps = [
            s for s in workflow["jobs"][job]["steps"] if "ARIZONA_API_USER" in s.get("env", {})
        ]
        assert len(steps) == 1, job
        for name in AZ_FAKE:
            assert steps[0]["env"][name] == f"${{{{ secrets.{name} }}}}"
    keys_file = tmp_path / "openstates-keys.env"
    out = run_deploy_keys_step(tmp_path, env, FAKE | AZ_FAKE, keys_file)
    assert out.returncode == 0, out.stdout + out.stderr
    names = [line.split("=", 1)[0] for line in keys_file.read_text().splitlines()]
    assert names[-2:] == ["ARIZONA_API_USER_B64", "ARIZONA_API_PASSWORD_B64"]
    logged = (tmp_path / "ssh-args").read_text() + out.stdout + out.stderr
    assert "test-key" not in logged
    assert "not-a-real-password" not in logged
