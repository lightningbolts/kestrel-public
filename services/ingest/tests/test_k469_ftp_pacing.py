"""Every FTP command to one host is paced across processes (rule 12, decisions 0079 and 0522).

The Texas bill poller (tx_tlo.live), the text worker (tx_tlo.text) and the witness list poller
(tx_witness.live) all read ftp.legis.state.tx.us under different cron locks. Each one goes
through `FtpClient`, whose `_PacedFTP` waits on the shared per-host slot before every control
command (USER, PASS, CLNT, MDTM, TYPE, PASV, RETR, LIST, QUIT) and before the connection. Here
two separate processes each run a real `FtpClient` session against a local FTP server, and the
server's own arrival times of every command, from both processes together, must be one
interval apart. A third process keyed on another host is not held up. No test calls the TLC.
"""

from __future__ import annotations

import multiprocessing
import socket
import socketserver
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from kestrel_ingest.adapters.tx_tlo import live as tlo_live
from kestrel_ingest.adapters.tx_tlo import parse as tlo_parse
from kestrel_ingest.adapters.tx_tlo import text as tlo_text
from kestrel_ingest.adapters.tx_witness import live as witness_live
from kestrel_ingest.adapters.tx_witness import parse as witness_parse
from wa_wslws.conftest import HOST as DB_HOST
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixture)

# One session's commands: USER, PASS, CLNT; MDTM, TYPE, PASV, RETR (a file); TYPE, PASV, LIST
# (a directory); QUIT.
SESSION_COMMANDS = 11
STAMP = "20261126041200"


class _Handler(socketserver.StreamRequestHandler):
    """A minimal anonymous FTP server: enough of RFC 959 for ftplib's login, MDTM, RETR, LIST,
    passive mode and QUIT. It records the arrival time of every command line."""

    server: _Server

    def _reply(self, line: str) -> None:
        self.wfile.write(f"{line}\r\n".encode())
        self.wfile.flush()

    def _data(self, payload: bytes) -> None:
        assert self.passive is not None
        conn, _ = self.passive.accept()
        self._reply("150 Opening data connection")
        with conn:
            conn.sendall(payload)
        self.passive.close()
        self.passive = None
        self._reply("226 Transfer complete")

    def handle(self) -> None:
        self.passive: socket.socket | None = None
        self._reply("220 test server")
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode().rstrip("\r\n")
            verb = line.split(" ", 1)[0].upper()
            with self.server.lock:
                self.server.log.append((time.time(), verb))
            if verb == "USER":
                self._reply("331 Send password")
            elif verb == "PASS":
                self._reply("230 Logged in")
            elif verb == "CLNT":
                self._reply("500 Unknown command")
            elif verb == "TYPE":
                self._reply("200 Type set")
            elif verb == "MDTM":
                self._reply(f"213 {STAMP}")
            elif verb == "PASV":
                self.passive = socket.socket()
                self.passive.bind(("127.0.0.1", 0))
                self.passive.listen(1)
                port = self.passive.getsockname()[1]
                self._reply(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
            elif verb == "RETR":
                self._data(b"<html>witness list</html>")
            elif verb == "LIST":
                self._data(b"12-01-26  10:00AM   100 HB00002H.htm\r\n")
            elif verb == "QUIT":
                self._reply("221 Bye")
                return
            else:
                self._reply("502 Not implemented")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.lock = threading.Lock()
        self.log: list[tuple[float, str]] = []


@pytest.fixture
def server() -> Iterator[_Server]:
    srv = _Server()
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()


def _env(env: dict[str, str]) -> None:
    import os

    for name in ("KESTREL_SHARED_PACING", "KESTREL_NORMALIZER_DATABASE_URL"):
        os.environ.pop(name, None)
    os.environ.update(env)


def _session(port: int, host: str, env: dict[str, str], interval: float) -> None:
    """One job's FTP session through the real FtpClient, keyed on `host`."""
    import ftplib

    _env(env)
    ftplib.FTP.port = port  # the class default (21) that FtpClient's connect uses
    from kestrel_ingest.http import FtpClient

    session = FtpClient("Kestrel/test", min_interval=interval).open(host)
    try:
        got = session.get(f"ftp://{host}/bills/89R/witlistbill/html/house_bills/HB00002H.htm")
        assert got.status == 200 and got.last_modified == STAMP
        assert session.dir_lines(f"ftp://{host}/bills/89R/witlistbill/html/house_bills")
    finally:
        session.close()


def _first_wait(host: str, env: dict[str, str], interval: float) -> float:
    """How long a fresh process waits for its first request to `host`."""
    _env(env)
    from kestrel_ingest.http import FtpClient

    client = FtpClient("Kestrel/test", min_interval=interval)
    start = time.monotonic()
    client._wait(host)
    return time.monotonic() - start


def _run(server: _Server, envs: list[dict[str, str]], interval: float) -> float:
    """Two jobs on one host at once, and meanwhile a first request to another host. Returns how
    long that other request waited."""
    port = server.server_address[1]
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(3) as pool:
        jobs = [
            pool.apply_async(_session, (port, "127.0.0.1", envs[i], interval)) for i in range(2)
        ]
        deadline = time.time() + 60
        while time.time() < deadline:
            with server.lock:
                if len(server.log) >= 4:
                    break
            time.sleep(0.05)
        other = pool.apply_async(_first_wait, ("localhost", envs[0], interval)).get(60)
        for job in jobs:
            job.get(120)
    return other


def _gaps(server: _Server) -> list[float]:
    with server.lock:
        stamps = sorted(t for t, _ in server.log)
    assert len(stamps) == 2 * SESSION_COMMANDS
    return [b - a for a, b in zip(stamps, stamps[1:], strict=False)]


def test_two_processes_share_one_slot_per_ftp_host(server: _Server, tmp_path: Path) -> None:
    """The file lock in KESTREL_RATE_DIR, at the deployed interval of one second."""
    env = {"KESTREL_RATE_DIR": str(tmp_path)}
    other = _run(server, [env, env], 1.0)
    assert min(_gaps(server)) >= 0.9
    assert other < 0.5


def test_two_machines_share_one_slot_per_ftp_host_through_the_database(
    server: _Server,
    tmp_path: Path,
    scratch_db: str,  # noqa: F811  (the fixture imported above)
) -> None:
    """ingest.host_pacing (decision 0079): each process has its own rate directory, as two
    machines would, so only the database slot keeps them apart."""
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{DB_HOST}:5432/{scratch_db}"
    envs = [
        {
            "KESTREL_RATE_DIR": str(tmp_path / f"machine-{i}"),
            "KESTREL_SHARED_PACING": "1",
            "KESTREL_NORMALIZER_DATABASE_URL": url,
        }
        for i in range(2)
    ]
    gap = 1.0
    other = _run(server, envs, gap)
    assert min(_gaps(server)) >= gap * 0.9
    assert other < 0.5


def test_the_three_texas_ftp_jobs_key_on_one_host() -> None:
    """The slot is keyed on the host string, so the three jobs must use the same one, and none
    may open its own ftplib connection around FtpClient."""
    assert tlo_parse.HOST == "ftp.legis.state.tx.us"
    for module in (tlo_live, tlo_text, witness_live, witness_parse):
        assert module.HOST == tlo_parse.HOST, module.__name__
        source = Path(module.__file__ or "").read_text()
        assert "ftplib" not in source and "socket" not in source, module.__name__
    assert issubclass(witness_live.WitnessFtp, tlo_live.TloFtp)
