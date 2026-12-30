"""K-439 (decision 0497): the worker server keeps itself on the newest deployable main.

Each test builds a bare origin, a "dev" clone that pushes to main, and a "host" clone checked out
detached, as /srv/kestrel is. The commits carry a stub infra/worker/deploy.sh that logs each
call (and fails, or waits, on request) and the real infra/worker/update.sh. The target check runs
the real kestrel_ingest.deploy_target with `--applied`, the revisions production has, so no test
needs a database; without a database URL the record step records nothing.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from kestrel_ingest import deploy_target

ROOT = Path(__file__).resolve().parents[3]
UPDATE = ROOT / "infra" / "worker" / "update.sh"
RUN = ROOT / "infra" / "worker" / "run.sh"
VERSIONS = "packages/schema/alembic/versions"

DEPLOY = """#!/usr/bin/env bash
sha="$(git rev-parse HEAD)"
echo "deploy $sha" >> "$OUT"
if [ -n "${HOLD:-}" ]; then
  touch "$TESTDIR/deploying"
  while [ ! -e "$TESTDIR/release" ]; do sleep 0.05; done
fi
if [ -e "$TESTDIR/fail-$sha" ]; then exit 1; fi
"""

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.test",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def migration(rev: str, down: str | None) -> str:
    return f"revision = {rev!r}\ndown_revision = {down!r}\n"


class Repos:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.origin = tmp / "origin.git"
        self.dev = tmp / "dev"
        self.host = tmp / "host"
        self.out = tmp / "out.log"
        self.git(tmp, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        self.git(tmp, "clone", "--quiet", str(self.origin), str(self.dev))
        self.write("infra/worker/deploy.sh", DEPLOY, mode=0o755)
        self.write("infra/worker/update.sh", UPDATE.read_text(), mode=0o755)
        self.write(f"{VERSIONS}/k_base.py", migration("k_base", None))
        self.base = self.commit("base")
        self.git(tmp, "clone", "--quiet", str(self.origin), str(self.host))
        self.git(self.host, "checkout", "--quiet", "--detach", self.base)

    def git(self, cwd: Path, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout.strip()

    def write(self, path: str, text: str, mode: int = 0o644) -> None:
        p = self.dev / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        p.chmod(mode)

    def commit(self, message: str) -> str:
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "--quiet", "--allow-empty", "-m", message)
        self.git(self.dev, "push", "--quiet", "origin", "HEAD:main")
        return self.git(self.dev, "rev-parse", "HEAD")

    def head(self) -> str:
        return self.git(self.host, "rev-parse", "HEAD")

    def deploys(self) -> list[str]:
        if not self.out.exists():
            return []
        return [line.split()[1] for line in self.out.read_text().splitlines()]

    def env(self, applied: str = "k_base", **extra: str) -> dict[str, str]:
        shim = self.tmp / "py"
        shim.write_text(f'#!/bin/sh\nexec {sys.executable} "$@" --applied {applied}\n')
        shim.chmod(0o755)
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("DATABASE_URL", "KESTREL_NORMALIZER_DATABASE_URL")
            and k != "KESTREL_INGEST_DATABASE_URL"
        }
        env.update(GIT_ENV)
        env.update(
            {
                "HOME": str(self.tmp),
                "OUT": str(self.out),
                "TESTDIR": str(self.tmp),
                "KESTREL_ENV_FILE": str(self.tmp / "missing.env"),
                "KESTREL_DEPLOY_LOCK": str(self.tmp / "deploy.lock"),
                "KESTREL_BOOT_MARKER": str(self.tmp / "boot-pending"),
                "KESTREL_DEPLOY_PYTHON": str(shim),
                "PYTHONPATH": str(ROOT / "services" / "ingest" / "src"),
            }
        )
        env.update(extra)
        return env

    def update(self, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.host / "infra" / "worker" / "update.sh"), *args],
            env=self.env(**extra),
            capture_output=True,
            text=True,
            timeout=60,
        )


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repos:
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    return Repos(tmp_path)


# The target (kestrel_ingest.deploy_target.pick).


def test_pick_takes_the_newest_commit_with_no_new_migration(repos: Repos) -> None:
    repos.commit("one")
    two = repos.commit("two")
    repos.git(repos.host, "fetch", "--quiet", "origin", "main")
    assert deploy_target.pick(repos.host, ["k_base"]) == two


def test_pick_stops_before_a_migration_production_has_not_applied(repos: Repos) -> None:
    one = repos.commit("one")
    repos.write(f"{VERSIONS}/k_new.py", migration("k_new", "k_base"))
    with_migration = repos.commit("migration")
    repos.commit("after it")
    repos.git(repos.host, "fetch", "--quiet", "origin", "main")
    assert deploy_target.pick(repos.host, ["k_base"]) == one
    # Once production has the migration, everything is deployable.
    assert deploy_target.pick(repos.host, ["k_new"]) == repos.git(repos.dev, "rev-parse", "HEAD")
    assert with_migration != one


def test_pick_with_no_database_takes_the_newest_commit(repos: Repos) -> None:
    repos.write(f"{VERSIONS}/k_new.py", migration("k_new", "k_base"))
    tip = repos.commit("migration")
    repos.git(repos.host, "fetch", "--quiet", "origin", "main")
    assert deploy_target.pick(repos.host, None) == tip


def test_pick_stays_at_head_when_main_has_nothing_new(repos: Repos) -> None:
    repos.git(repos.host, "fetch", "--quiet", "origin", "main")
    assert deploy_target.pick(repos.host, ["k_base"]) == repos.base


def test_behind_since_is_the_oldest_missing_commit(repos: Repos) -> None:
    one = repos.commit("one")
    two = repos.commit("two")
    repos.git(repos.host, "fetch", "--quiet", "origin", "main")
    since = deploy_target.behind_since(repos.host, two)
    stamp = repos.git(repos.dev, "show", "-s", "--format=%cI", one)
    assert since is not None and since.isoformat() == stamp.replace("Z", "+00:00")
    assert deploy_target.behind_since(repos.host, repos.base) is None


# update.sh.


def test_a_new_commit_with_no_migration_is_deployed_once(repos: Repos) -> None:
    tip = repos.commit("no migration")
    out = repos.update()
    assert out.returncode == 0, out.stdout + out.stderr
    assert repos.head() == tip
    assert repos.deploys() == [tip]
    assert f"{repos.base[:8]} -> {tip[:8]}" in out.stdout
    # The checkout is detached, on no branch.
    assert repos.git(repos.host, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    # A second run finds nothing new and deploys nothing.
    again = repos.update()
    assert again.returncode == 0 and "current at" in again.stdout
    assert repos.deploys() == [tip]


def test_a_commit_whose_migration_is_not_applied_is_not_passed(repos: Repos) -> None:
    one = repos.commit("no migration")
    repos.write(f"{VERSIONS}/k_new.py", migration("k_new", "k_base"))
    repos.commit("migration")
    repos.commit("after it")
    out = repos.update()
    assert out.returncode == 0, out.stdout + out.stderr
    assert repos.head() == one
    assert repos.deploys() == [one]
    assert repos.update().returncode == 0
    assert repos.head() == one and repos.deploys() == [one]


def test_a_dirty_tree_is_left_alone_and_logged(repos: Repos) -> None:
    repos.commit("new")
    deploy = repos.host / "infra" / "worker" / "deploy.sh"
    edited = deploy.read_text() + "# a hand edit\n"
    deploy.write_text(edited)
    out = repos.update()
    assert out.returncode == 1
    assert "local edits" in out.stdout and "infra/worker/deploy.sh" in out.stdout
    assert repos.head() == repos.base
    assert deploy.read_text() == edited
    assert repos.deploys() == []


def test_a_failed_deploy_leaves_head_on_the_old_commit(repos: Repos) -> None:
    tip = repos.commit("broken")
    (repos.tmp / f"fail-{tip}").touch()
    out = repos.update()
    assert out.returncode == 1
    assert "deploy.sh failed" in out.stdout
    assert repos.head() == repos.base
    # The new commit's deploy ran and failed; the old commit's deploy ran again to restore it.
    assert repos.deploys() == [tip, repos.base]


def test_a_second_run_exits_on_the_lock_without_deploying(repos: Repos) -> None:
    tip = repos.commit("new")
    first = subprocess.Popen(
        [str(repos.host / "infra" / "worker" / "update.sh")],
        env=repos.env(HOLD="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.time() + 30
        while not (repos.tmp / "deploying").exists():
            assert time.time() < deadline and first.poll() is None
            time.sleep(0.05)
        second = repos.update()
        assert second.returncode == 0
        assert "another deploy holds the lock" in second.stdout
        assert repos.deploys() == [tip]
    finally:
        (repos.tmp / "release").touch()
        first.wait(timeout=30)
    assert first.returncode == 0
    assert repos.deploys() == [tip]


def test_the_ci_lock_holder_blocks_the_timer(repos: Repos) -> None:
    repos.commit("new")
    with open(repos.tmp / "deploy.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        out = repos.update()
    assert out.returncode == 0 and "holds the lock" in out.stdout
    assert repos.deploys() == []


def test_the_boot_run_clears_the_marker(repos: Repos) -> None:
    tip = repos.commit("new")
    marker = repos.tmp / "boot-pending"
    marker.touch()
    out = repos.update("--boot")
    assert out.returncode == 0, out.stdout + out.stderr
    assert repos.head() == tip
    assert not marker.exists()


def test_the_boot_marker_clears_even_when_the_update_fails(repos: Repos) -> None:
    tip = repos.commit("broken")
    (repos.tmp / f"fail-{tip}").touch()
    marker = repos.tmp / "boot-pending"
    marker.touch()
    assert repos.update("--boot").returncode == 1
    assert not marker.exists()


# run.sh's boot wait.


def _run_job(tmp: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\necho "job ran: $*"\n')
    uv.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp),
        "KESTREL_ENV_FILE": str(tmp / "missing.env"),
        "KESTREL_WORKER_DISABLED_FILE": str(tmp / "worker.disabled"),
        "KESTREL_BOOT_MARKER": str(tmp / "boot-pending"),
        "KESTREL_SKIP_SCHEMA_GUARD": "1",
        "KESTREL_RATE_DIR": str(tmp / "rate"),
    }
    env.update(extra)
    return subprocess.run(
        [str(RUN), "python", "-m", "kestrel_ingest.alerts"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_run_sh_waits_for_the_boot_update(tmp_path: Path) -> None:
    marker = tmp_path / "boot-pending"
    marker.touch()
    out = _run_job(tmp_path)
    assert out.returncode == 0, out.stderr
    assert "waiting for the boot update" in out.stdout
    assert "job ran" not in out.stdout
    # update.sh removes the marker: the next start runs.
    marker.unlink()
    out = _run_job(tmp_path)
    assert "job ran: run --frozen --no-dev python -m kestrel_ingest.alerts" in out.stdout


def test_run_sh_runs_after_fifteen_minutes_without_the_update(tmp_path: Path) -> None:
    marker = tmp_path / "boot-pending"
    marker.touch()
    old = time.time() - 15 * 60 - 5
    os.utime(marker, (old, old))
    out = _run_job(tmp_path)
    assert "job ran" in out.stdout
    assert "waiting" not in out.stdout


def test_the_crontab_runs_the_update_every_ten_minutes_and_at_boot() -> None:
    lines = [
        x
        for x in (ROOT / "infra" / "cron" / "crontab").read_text().splitlines()
        if "infra/worker/update.sh" in x and not x.startswith("#")
    ]
    assert lines == [
        "*/10 * * * * /srv/kestrel/infra/worker/update.sh >> /var/log/kestrel/update.log 2>&1",
        "@reboot touch /var/lib/kestrel/boot-pending; /srv/kestrel/infra/worker/update.sh --boot"
        " >> /var/log/kestrel/update.log 2>&1",
    ]
    assert 'marker="${KESTREL_BOOT_MARKER:-/var/lib/kestrel/boot-pending}"' in UPDATE.read_text()
    assert "/var/lib/kestrel/boot-pending" in RUN.read_text()


def test_ci_deploy_sh_and_update_sh_share_one_lock() -> None:
    lock = "/tmp/kestrel-deploy.lock"
    assert f"KESTREL_DEPLOY_LOCK:-{lock}" in UPDATE.read_text()
    assert f"KESTREL_DEPLOY_LOCK:-{lock}" in (ROOT / "infra" / "worker" / "deploy.sh").read_text()
    flow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
    worker = flow.split("\n  worker:\n", 1)[1]
    assert f"exec 9>>{lock}; flock -w 600 9" in worker
    assert "KESTREL_DEPLOY_LOCKED=1" in worker
    assert "sleep 120" in worker and '"$status" -eq 255' in worker


def test_update_sh_never_resets_cleans_or_migrates() -> None:
    text = UPDATE.read_text()
    for banned in ("reset --hard", "git clean", "git switch", "alembic", "make migrate"):
        assert banned not in text
    assert shutil.which("flock")
