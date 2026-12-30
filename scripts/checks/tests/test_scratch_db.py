"""Scratch databases are dropped once the fixture or test that made them is done (decision 0547),
or together at the end of the run with KESTREL_SCRATCH_DROP=end, and a killed run's by the next run
or `make clean-test-dbs` (scratch_db.py, decision 0271)."""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
import uuid
from pathlib import Path

import pg8000.dbapi
import pytest

from scripts.testing import clean_test_dbs, scratch_db

ROOT = Path(__file__).resolve().parents[3]
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")


def _admin(sql: str) -> list[tuple[object, ...]]:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute(sql)
        return [tuple(r) for r in cur.fetchall()] if cur.description else []
    finally:
        conn.close()


def test_no_test_drops_a_database_as_it_finishes() -> None:
    """A drop in a test file only clears a leftover right before the create that reuses its name."""
    offenders = []
    for path in sorted((ROOT / "services").glob("*/tests/**/*.py")):
        lines = path.read_text().splitlines()
        for i, line in enumerate(lines):
            if re.search(r"drop database", line, re.I):
                ahead = "\n".join(lines[i + 1 : i + 6])
                if not re.search(r"create database", ahead, re.I):
                    offenders.append(f"{path.relative_to(ROOT)}:{i + 1}")
    assert offenders == [], "release the database with scratch_db.release() instead"


def test_released_databases_are_dropped_together_at_the_end() -> None:
    names = [f"{DB}_z{uuid.uuid4().hex[:8]}" for _ in range(3)]
    for name in names:
        _admin(f'create database "{name}"')
        scratch_db.release(name)
    scratch_db.release(names[0])
    assert scratch_db.released().count(names[0]) == 1
    left = "', '".join(names)
    assert len(_admin(f"select 1 from pg_database where datname in ('{left}')")) == 3
    scratch_db.drop_released()
    assert _admin(f"select 1 from pg_database where datname in ('{left}')") == []
    assert scratch_db.released() == []


def _exists(name: str) -> bool:
    return bool(_admin(f"select 1 from pg_database where datname = '{name}'"))


def test_every_scratch_name_a_test_makes_has_a_known_tag() -> None:
    """make clean-test-dbs finds leftovers by SCRATCH_NAME, so every test's names must match it."""
    made = re.compile(r'f"\{[A-Za-z_]+\}_([a-z0-9]+)\{uuid\.uuid4\(\)\.hex\[:(\d+)\]\}"')
    found: dict[str, str] = {}
    for path in sorted(
        [*(ROOT / "services").glob("*/tests/**/*.py"), *(ROOT / "scripts").glob("**/tests/*.py")]
    ):
        for m in made.finditer(path.read_text()):
            found[f"{path.relative_to(ROOT)}:{m.group(1)}"] = (
                f"kestrel_k1_{m.group(1)}{'a' * int(m.group(2))}"
            )
    assert len(found) > 10
    missed = [where for where, name in found.items() if not scratch_db.SCRATCH_NAME.match(name)]
    assert missed == [], "add the tag to scratch_db.SCRATCH_TAGS"


def test_named_databases_are_not_scratch_names() -> None:
    for name in (
        "kestrel",
        "kestrel_k175",
        "kestrel_k49_bench",
        "kestrel_c4ee20bf",  # a worktree named after a short commit hash
        "kestrel_t1a2b3c4",
        "kestrel_k175t",
        "kestrel_dashjob",
        "kestrel_k43b_dashweb",
        "kestrel_shm_os_live_test",
        "kestrel_xw1a2b3c4",
        "template_postgis",
        "postgres",
    ):
        assert not scratch_db.SCRATCH_NAME.match(name), name
    for name in (
        "kestrel_t1a2b3c4d",
        "kestrel_k175t_dash0f0f0f0f",
        "k180_r12345678",
        "kestrel_k175t_k175b123abc",
        "ci_1_1_xw1a2b3c4d",  # an xdist worker's base (decision 0501)
    ):
        assert scratch_db.SCRATCH_NAME.match(name), name


def _dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_a_killed_runs_databases_are_dropped_by_the_next_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KESTREL_SCRATCH_LEDGER_DIR", str(tmp_path))
    dead, live = (f"{DB}_t{uuid.uuid4().hex[:8]}" for _ in range(2))
    for name in (dead, live):
        _admin(f'create database "{name}"')
    host = socket.gethostname()
    dead_ledger = tmp_path / f"{host}-{_dead_pid()}.txt"
    # A dev database named in a ledger is never dropped: only scratch-shaped names are.
    dead_ledger.write_text(f"{scratch_db.HOST}\t{dead}\n{scratch_db.HOST}\t{DB}\n")
    live_ledger = tmp_path / f"{host}-{os.getppid()}.txt"
    live_ledger.write_text(f"{scratch_db.HOST}\t{live}\n")
    try:
        assert scratch_db.drop_orphans() == [dead]
        assert not _exists(dead) and not dead_ledger.exists()
        assert _exists(live) and live_ledger.exists() and _exists(DB)
    finally:
        _admin(f'drop database if exists "{live}" with (force)')
        _admin(f'drop database if exists "{dead}" with (force)')


def test_clean_test_dbs_drops_only_unused_scratch_databases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KESTREL_SCRATCH_LEDGER_DIR", str(tmp_path))
    base = DB + "_clean" + uuid.uuid4().hex[:8]  # a named base, not itself scratch-shaped
    scratch, busy, template = (f"{base}_{tag}{uuid.uuid4().hex[:8]}" for tag in ("t", "dash", "r"))
    named = [base, f"{base}_k49_bench", f"{base}_k175"]
    for name in [scratch, busy, template, *named]:
        _admin(f'create database "{name}"')
    _admin(f'alter database "{template}" is_template true')
    holder = pg8000.dbapi.connect(host=HOST, database=busy, user="kestrel", password="kestrel")
    try:
        assert clean_test_dbs.main(["--dry-run", "--prefix", base]) == 0
        assert _exists(scratch)
        assert clean_test_dbs.main(["--prefix", base]) == 0
        assert not _exists(scratch)
        assert all(_exists(n) for n in [busy, template, *named])
    finally:
        holder.close()
        _admin(f'alter database "{template}" is_template false')
        for name in [scratch, busy, template, *named]:
            _admin(f'drop database if exists "{name}" with (force)')


def test_a_terminated_run_still_drops_its_databases(tmp_path: Path) -> None:
    """A timed-out command gets SIGTERM; the root conftest turns it into an interrupt."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}"')
    test = tmp_path / "test_wait.py"
    test.write_text(
        "import os, time\n"
        "from scripts.testing import scratch_db\n"
        "def test_wait():\n"
        "    scratch_db.release(os.environ['SCRATCH_NAME'])\n"
        "    print('ready', flush=True)\n"
        "    time.sleep(60)\n"
    )
    env = {
        **os.environ,
        "SCRATCH_NAME": name,
        "PYTHONPATH": str(ROOT),
        "KESTREL_SCRATCH_LEDGER_DIR": str(tmp_path),
    }
    # The inner run starts in a folder under the outer run's --basetemp, which pytest refuses
    # as its own base folder, so it must not inherit CI's options (decision 0475).
    env.pop("PYTEST_ADDOPTS", None)
    args = [
        "-m",
        "pytest",
        "-p",
        "conftest",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        str(tmp_path),
        "-s",
        str(test),
    ]
    run = subprocess.Popen(
        [sys.executable, *args], cwd=tmp_path, env=env, stdout=subprocess.PIPE, text=True
    )
    try:
        assert run.stdout is not None
        for line in run.stdout:
            if "ready" in line:
                break
        run.send_signal(signal.SIGTERM)
        run.wait(timeout=30)
        assert not _exists(name)
    finally:
        run.kill()
        _admin(f'drop database if exists "{name}" with (force)')


def test_a_failed_drop_keeps_the_ledger_and_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KESTREL_SCRATCH_LEDGER_DIR", str(tmp_path))
    monkeypatch.setattr(scratch_db, "_released", [])

    def refuse(name: str, force: bool = True) -> None:
        raise OSError("server restarting")

    monkeypatch.setattr(scratch_db, "_drop", refuse)
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    scratch_db.release(name)
    scratch_db.drop_released()
    assert "1 scratch databases were not dropped" in capsys.readouterr().err
    ledger = tmp_path / f"{socket.gethostname()}-{os.getpid()}.txt"
    assert ledger.read_text() == f"{scratch_db.HOST}\t{name}\n"


def test_orphan_cleanup_honors_the_prefix_and_spares_open_databases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KESTREL_SCRATCH_LEDGER_DIR", str(tmp_path))
    base = DB + "_orph" + uuid.uuid4().hex[:8]
    other = DB + "_else" + uuid.uuid4().hex[:8]
    gone, opened, elsewhere = (f"{b}_t{uuid.uuid4().hex[:8]}" for b in (base, base, other))
    for name in (gone, opened, elsewhere):
        _admin(f'create database "{name}"')
    ledger = tmp_path / f"{socket.gethostname()}-{_dead_pid()}.txt"
    ledger.write_text("".join(f"{scratch_db.HOST}\t{n}\n" for n in (gone, opened, elsewhere)))
    holder = pg8000.dbapi.connect(host=HOST, database=opened, user="kestrel", password="kestrel")
    try:
        assert clean_test_dbs.main(["--prefix", base]) == 0
        assert not _exists(gone)
        assert _exists(opened) and _exists(elsewhere)
        # What was not dropped stays in the ledger for the next run.
        assert (
            ledger.read_text() == f"{scratch_db.HOST}\t{opened}\n{scratch_db.HOST}\t{elsewhere}\n"
        )
    finally:
        holder.close()
    assert scratch_db.drop_orphans() == sorted([opened, elsewhere])
    assert not ledger.exists()
    for name in (gone, opened, elsewhere):
        _admin(f'drop database if exists "{name}" with (force)')


def test_a_worker_base_and_its_children_are_dropped_only_once_its_worker_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two xdist workers' ledgers: a live worker's databases survive drop_orphans(), a dead one's
    go, with everything named after its base (decision 0501)."""
    monkeypatch.setenv("KESTREL_SCRATCH_LEDGER_DIR", str(tmp_path))
    run = uuid.uuid4().hex
    live_base, dead_base = (scratch_db.worker_base(DB, run, w) for w in ("gw0", "gw1"))
    live = [live_base, f"{live_base}_t{uuid.uuid4().hex[:8]}", f"{live_base}_k352_test"]
    dead = [dead_base, f"{dead_base}_t{uuid.uuid4().hex[:8]}", f"{dead_base}_k352_test"]
    for name in live + dead:
        _admin(f'create database "{name}"')
    sibling = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    host = socket.gethostname()
    # A worker's ledger names its base and its released copies; derived fixed names are not in it.
    (tmp_path / f"{host}-{sibling.pid}.txt").write_text(
        f"{scratch_db.HOST}\t{live[0]}\n{scratch_db.HOST}\t{live[1]}\n"
    )
    (tmp_path / f"{host}-{_dead_pid()}.txt").write_text(
        f"{scratch_db.HOST}\t{dead[0]}\n{scratch_db.HOST}\t{dead[1]}\n"
    )
    try:
        assert scratch_db.drop_orphans() == sorted(dead)
        assert all(_exists(n) for n in live) and not any(_exists(n) for n in dead)
        sibling.kill()
        sibling.wait()
        assert scratch_db.drop_orphans() == sorted(live)
        assert not any(_exists(n) for n in live) and list(tmp_path.iterdir()) == []
    finally:
        sibling.kill()
        for name in live + dead:
            _admin(f'drop database if exists "{name}" with (force)')


def test_parallel_workers_keep_their_own_databases_and_drop_them_all_at_the_end(
    tmp_path: Path,
) -> None:
    """A real `pytest -n 2` run: each worker works in its own copy of the base, a worker's
    drop_orphans() leaves its live sibling's databases alone, and the end drops them all."""
    seen = tmp_path / "seen"
    seen.mkdir()
    test = tmp_path / "test_two.py"
    test.write_text(
        "import os, time, uuid\n"
        "from pathlib import Path\n"
        "import pg8000.dbapi\n"
        "from scripts.testing import scratch_db\n"
        "SEEN = Path(os.environ['SEEN'])\n"
        "def admin(sql):\n"
        "    c = pg8000.dbapi.connect(host=scratch_db.HOST, database='postgres',"
        " user='kestrel', password='kestrel')\n"
        "    c.autocommit = True\n"
        "    cur = c.cursor(); cur.execute(sql)\n"
        "    rows = cur.fetchall() if cur.description else []\n"
        "    c.close(); return rows\n"
        "def test_worker():\n"
        "    me = os.environ['PYTEST_XDIST_WORKER']\n"
        "    base = os.environ['KESTREL_DB_NAME']\n"
        "    assert scratch_db.WORKER_BASE.match(base)\n"
        "    name = f'{base}_t{uuid.uuid4().hex[:8]}'\n"
        '    admin(f\'create database "{name}" template "{base}"\')\n'
        "    scratch_db.release(name)\n"
        '    admin(f\'create database "{base}_k352_test" template "{base}"\')\n'
        "    (SEEN / me).write_text(f'{base}\\n{name}\\n{base}_k352_test\\n')\n"
        "    deadline = time.monotonic() + 60\n"
        "    while len(list(SEEN.iterdir())) < 2 and time.monotonic() < deadline:\n"
        "        time.sleep(0.1)\n"
        "    scratch_db.drop_orphans()\n"
        "    for path in SEEN.iterdir():\n"
        "        for n in path.read_text().split():\n"
        "            assert admin(f\"select 1 from pg_database where datname = '{n}'\"), n\n"
        "    time.sleep(1)  # the sibling checks too before either worker ends\n"
    )
    env = {
        **os.environ,
        "SEEN": str(seen),
        "PYTHONPATH": str(ROOT),
        "KESTREL_SCRATCH_LEDGER_DIR": str(tmp_path / "ledgers"),
    }
    env.pop("PYTEST_ADDOPTS", None)  # see test_a_terminated_run_still_drops_its_databases
    args = ["-p", "conftest", "-p", "no:cacheprovider", "--rootdir", str(tmp_path)]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", *args, "-n", "2", "--dist", "each", str(test)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    names = [n for path in seen.iterdir() for n in path.read_text().split()]
    try:
        assert done.returncode == 0, done.stdout + done.stderr
        assert len(names) == 6 and len(set(names)) == 6
        assert [n for n in names if _exists(n)] == []
        assert list((tmp_path / "ledgers").iterdir()) == []
    finally:
        for name in names:
            _admin(f'drop database if exists "{name}" with (force)')


INNER_ONE = """
import os, time
import pg8000.dbapi, pytest
from scripts.testing import scratch_db

M, F, B, T = (os.environ[k] for k in ("M", "F", "B", "T"))
AT_END = os.environ.get("KESTREL_SCRATCH_DROP") == "end"


def admin(sql):
    conn = pg8000.dbapi.connect(host=scratch_db.HOST, database="postgres", user="kestrel",
                                password="kestrel")
    try:
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute(sql)
        return cur.fetchall() if cur.description else []
    finally:
        conn.close()


def exists(name):
    return bool(admin(f"select 1 from pg_database where datname = '{name}'"))


def gone_soon(name):
    for _ in range(300):
        if not exists(name):
            return True
        time.sleep(0.1)
    return False


def made(name):
    admin(f'create database "{name}"')
    scratch_db.release(name)
    return name


@pytest.fixture(scope="module")
def shared():
    return made(M)


@pytest.fixture
def per_test():
    yield made(F)


def test_a(shared, per_test):
    assert exists(M) and exists(F)


def test_b(shared):
    assert exists(M)
    assert exists(F) if AT_END else gone_soon(F), "a function fixture's copy goes after its test"


def test_c():
    made(B)


def test_d(shared):
    assert exists(B) if AT_END else gone_soon(B), "a copy made in a test body goes after it"
    assert exists(M), "a module fixture's copy stays while the module runs"


@pytest.fixture
def late():
    admin(f'create database "{T}"')
    yield
    scratch_db.release(T)  # some fixtures release in their own teardown


def test_f(late):
    pass


def test_g():
    assert exists(T) if AT_END else gone_soon(T), "released in teardown, it goes with its test"
"""

INNER_TWO = """
from test_one import AT_END, M, exists, gone_soon


def test_e():
    assert exists(M) if AT_END else gone_soon(M), "a module fixture's copy goes after the module"
"""


def _inner_run(tmp_path: Path, names: dict[str, str], extra: dict[str, str]) -> None:
    (tmp_path / "test_one.py").write_text(INNER_ONE)
    (tmp_path / "test_two.py").write_text(INNER_TWO)
    env = {
        **os.environ,
        **names,
        **extra,
        "PYTHONPATH": f"{ROOT}{os.pathsep}{tmp_path}",
        "KESTREL_SCRATCH_LEDGER_DIR": str(tmp_path),
    }
    env.pop("PYTEST_ADDOPTS", None)  # see test_a_terminated_run_still_drops_its_databases
    if "KESTREL_SCRATCH_DROP" not in extra:
        env.pop("KESTREL_SCRATCH_DROP", None)
    args = ["-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "-p", "no:randomly"]
    run = subprocess.run(
        [sys.executable, *args, "--rootdir", str(tmp_path), "-q", "test_one.py", "test_two.py"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.parametrize("mode", ["owner", "end"])
def test_each_copy_is_dropped_when_its_owner_is_done(tmp_path: Path, mode: str) -> None:
    names = {k: f"{DB}_t{uuid.uuid4().hex[:8]}" for k in ("M", "F", "B", "T")}
    extra = {"KESTREL_SCRATCH_DROP": "end"} if mode == "end" else {}
    try:
        _inner_run(tmp_path, names, extra)
        assert not any(_exists(n) for n in names.values()), "and nothing is left after the run"
    finally:
        for name in names.values():
            _admin(f'drop database if exists "{name}" with (force)')


def test_finish_drops_on_the_background_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_SCRATCH_DROP", raising=False)
    owner = object()
    names = [f"{DB}_z{uuid.uuid4().hex[:8]}" for _ in range(3)]
    scratch_db.push_owner(owner)
    try:
        for name in names:
            _admin(f'create database "{name}"')
            scratch_db.release(name)
    finally:
        scratch_db.pop_owner(owner)
    scratch_db.finish(owner)
    scratch_db.wait_for_drops()
    assert not any(_exists(n) for n in names)
    assert not set(names) & set(scratch_db.released()), "a dropped copy is no longer released"
