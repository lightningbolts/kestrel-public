"""Texas version text from the Texas Legislative Council's FTP site (K-248, decision 0323).

    python -m kestrel_ingest.adapters.tx_tlo.text [--minutes 55] [--session 89R ...]

Every Texas version Kestrel holds links its printed PDF on capitol.texas.gov
(`.../tlodocs/<session>/billtext/pdf/HB01200I.PDF`), from this adapter's bill files or from Open
States, which reads the same files. The TLC publishes the same PDFs, byte for byte, at
`ftp.legis.state.tx.us/bills/<session>/billtext/pdf/<type>/<group>/HB01200I.pdf`, where `<type>`
is `house_bills`, `senate_joint_resolutions` and so on and `<group>` is a hundred bills
(`HB01200_HB01299`). The TLC's acceptable-use notice asks data users to read the FTP site, not the
website. FTP has no robots.txt, so a run keeps one login and one paced command a second (rules 12
and 13, decision 0230).

* **Matching.** A file's name is the bill and the version (`HB01200I`: HB 1200, Introduced). It
  fills the versions whose URL names the same session and file; the bill's type and number must
  equal the file name's (rule 6), or the file is skipped and counted.
* **Listing.** The FTP LIST of a folder gives each entry's time and size. A run lists the
  session's type folders, then each group folder whose time changed since the last run, that
  holds a version with no text, or, once a day, every group of the two newest sessions. Older
  sessions are walked only while one of their versions still has no text.
* **Reading.** A run reads the versions with no text, and the versions with text only of the
  bills whose files are new or changed in a group's listing (K-312, decision 0385).
* **Writing.** `text.bulk`: each PDF raw first (rule 3), then the fleet's `publish_texts` and the
  versions' `fetch_text` jobs marked done. A file whose time or size changed replaces a stored
  text that differs; the same text writes nothing (rule 4). The first run is a backfill; no run
  records an event (rule 5).
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.tx_tlo.parse import HOST, TX
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
)
from kestrel_ingest.text import bulk
from kestrel_ingest.text.fetch import TextStore, read_text

SOURCE = "tx-tlo-text"
FTP = f"ftp://{HOST}"
NEWEST = 2  # sessions whose every group is listed again once a day
FULL_EVERY = timedelta(hours=24)

# `.../tlodocs/90R/billtext/pdf/HB01200I.PDF`, any host and letter case.
_URL = re.compile(r"/tlodocs/(\d{2}[R0-9])/billtext/pdf/([A-Z]+)(\d{5})([A-Z]+)\.pdf$", re.I)
_SESSION = re.compile(r"^\d{2}[R0-9]$")  # '89R', '891': the FTP folder is the session's name
_FILE = re.compile(r"^([A-Z]+)(\d{5})([A-Z]+)\.pdf$", re.I)
# '11-17-26  12:42PM               107114 HB01200I.pdf' or '...  <DIR>          house_bills'
_LIST = re.compile(r"^(\d\d-\d\d-\d\d)\s+(\d\d:\d\d[AP]M)\s+(<DIR>|\d+)\s+(.+)$")


def key(url: str) -> str | None:
    """The bulk file a version URL names: '90R/HB01200I'."""
    m = _URL.search(url)
    return f"{m[1].upper()}/{m[2].upper()}{m[3]}{m[4].upper()}" if m else None


@dataclass(frozen=True)
class Entry:
    name: str
    folder: bool
    marker: str  # the listed time and size


def entries(lines: Sequence[str]) -> list[Entry]:
    """The entries of a LIST answer (the server's MS-DOS style). A line of another shape is a
    changed server and stops the run."""
    out = []
    for line in lines:
        if not line.strip():
            continue
        m = _LIST.match(line.strip())
        if m is None:
            raise ValueError(f"unexpected LIST line: {line!r}")
        out.append(Entry(m[4], m[3] == "<DIR>", f"{m[1]} {m[2]} {m[3]}"))
    return out


def group_of(bill_type: str, number: int) -> str:
    """The folder of a hundred bills: HB 1200 is in 'HB01200_HB01299', HB 5 in 'HB00001_HB00099'."""
    low = max(number // 100 * 100, 1)
    return f"{bill_type}{low:05d}_{bill_type}{number // 100 * 100 + 99:05d}"


def identity(found: Sequence[bulk.Target], name: str) -> tuple[list[bulk.Target], int]:
    """The versions whose bill is the one the file names (rule 6), and how many were not."""
    m = _FILE.match(name)
    if m is None:
        return [], len(found)
    ok = [t for t in found if t.bill_type == m[1].upper() and t.number == int(m[2])]
    return ok, len(found) - len(ok)


def read(url: str) -> Any:
    return lambda body: read_text(url, body, "application/pdf", "application/pdf")


class Loader:
    """One run over the FTP site, on one paced login."""

    def __init__(
        self,
        conn: Any,
        store: TextStore,
        ftp: Any,
        run_id: int,
        cursor: dict[str, Any],
        counts: Counter[str],
        deadline: bulk.Deadline,
        now: datetime,
    ) -> None:
        self.conn, self.store, self.ftp, self.run_id = conn, store, ftp, run_id
        self.dirs: dict[str, str] = cursor.setdefault("dirs", {})
        self.files: dict[str, str] = {}  # the session's file markers, by URL
        self.full: dict[str, str] = cursor.setdefault("full", {})
        self.cursor = cursor
        self.counts, self.deadline, self.now = counts, deadline, now
        self.errors: list[dict[str, str]] = []
        self.queue: list[tuple[bulk.Fetched, str, str]] = []  # (payload, path, marker)

    def listing(self, path: str) -> list[Entry]:
        lines = self.ftp.dir_lines(FTP + path)
        body = ("\r\n".join(lines) + "\r\n").encode("utf-8")
        bulk.store_listing(
            self.conn, self.store, self.run_id, SOURCE, FTP + path, datetime.now(UTC), body
        )
        self.counts["listings"] += 1
        return entries(lines)

    def session(
        self,
        session: str,
        found: dict[str, list[bulk.Target]],
        newest: bool,
        session_ids: Sequence[str] = (),
    ) -> None:
        """Walk one session's folders. `found` holds the versions with no text; the versions
        with text of `session_ids` are read for new or changed files only."""
        mine = {k.split("/", 1)[1]: v for k, v in found.items() if k.startswith(f"{session}/")}
        need = {
            group_of(t.bill_type, t.number) for ts in mine.values() for t in ts if not t.has_text
        }
        last = self.full.get(session)
        full = newest and (last is None or self.now - datetime.fromisoformat(last) >= FULL_EVERY)
        if not need and not full:
            return
        root = f"/bills/{session}/billtext/pdf"
        self.files = bulk.seen(self.conn, SOURCE, f"{FTP}{root}/")
        for kind in self.listing(root):
            if not kind.folder or self.deadline.passed():
                continue
            for group in self.listing(f"{root}/{kind.name}"):
                path = f"{root}/{kind.name}/{group.name}"
                if not group.folder or self.deadline.passed():
                    continue
                if not full and group.name not in need and self.dirs.get(path) == group.marker:
                    continue
                if self.group(path, mine, session, session_ids):
                    self.dirs[path] = group.marker
        if full and not self.deadline.passed():
            self.full[session] = self.now.isoformat()

    def group(
        self,
        path: str,
        mine: dict[str, list[bulk.Target]],
        session: str = "",
        session_ids: Sequence[str] = (),
    ) -> bool:
        """Queue the group's files that fill a version. True when nothing in it failed."""
        ok = True
        known: dict[str, str] = {}  # files whose versions already have this text
        listed = self.listing(path)
        mine = self.with_text(path, listed, mine, session, session_ids)
        for f in listed:
            if f.folder:
                continue
            stem = f.name.rsplit(".", 1)[0].upper()
            fpath = f"{path}/{f.name}"
            found, wrong = identity(mine.get(stem, []), f.name)
            self.counts["identity_mismatch"] += wrong
            if not found:
                continue
            fetch, changed = bulk.wanted(found, f.marker, self.files.get(FTP + fpath))
            if not fetch:
                if self.files.get(FTP + fpath) != f.marker:
                    known[FTP + fpath] = f.marker
                continue
            if self.deadline.passed():
                ok = False
                break
            ok = self.fetch(fpath, f.marker, fetch, changed) and ok
        bulk.remember(self.conn, SOURCE, known)
        self.files.update(known)
        return self.flush() and ok

    def with_text(
        self,
        path: str,
        listed: Sequence[Entry],
        mine: dict[str, list[bulk.Target]],
        session: str,
        session_ids: Sequence[str],
    ) -> dict[str, list[bulk.Target]]:
        """`mine` with the versions that have text of the files new or changed in this listing:
        only those can be fetched again (`bulk.wanted`) or remembered."""
        bills: set[tuple[str, int]] = set()
        for f in listed:
            m = None if f.folder else _FILE.match(f.name)
            if m is not None and self.files.get(f"{FTP}{path}/{f.name}") != f.marker:
                bills.add((m[1].upper(), int(m[2])))
        extra = bulk.with_text(self.conn, TX, key, session_ids, bills)
        if not extra:
            return mine
        out = {k: list(v) for k, v in mine.items()}
        for k, ts in extra.items():
            s, stem = k.split("/", 1)
            if s == session:
                out.setdefault(stem, []).extend(ts)
        return out

    def fetch(self, path: str, marker: str, to: list[bulk.Target], changed: bool) -> bool:
        resp = self.ftp.get(FTP + path, mdtm=False)
        if resp.status != 200:
            self.counts["missing"] += 1
            self.errors.append({"ref": path, "error": f"FTP {resp.status}"})
            return False
        self.counts["fetched"] += 1
        self.queue.append(
            (
                bulk.Fetched(
                    tuple(to),
                    FTP + path,
                    datetime.now(UTC),
                    "application/pdf",
                    resp.body,
                    read(to[0].url),
                    replace=changed,
                ),
                path,
                marker,
            )
        )
        return len(self.queue) < bulk.BATCH or self.flush()

    def flush(self) -> bool:
        if not self.queue:
            return True
        queue, self.queue = self.queue, []
        out = bulk.publish(
            self.conn,
            self.store,
            self.run_id,
            SOURCE,
            [q[0] for q in queue],
            self.counts,
            note=f"text from {SOURCE}",
        )
        self.errors += out.errors
        done = {f.source_url: marker for f, _, marker in queue if f.source_url not in out.failed}
        bulk.remember(self.conn, SOURCE, done)
        self.files.update(done)
        save_cursor(self.conn, SOURCE, TX, Cursor(self.cursor))
        return not out.failed


def session_ids(sessions: Sequence[bulk.Session]) -> dict[str, str]:
    """The ids of the sessions an FTP folder can name ('89R', '891'), by that name."""
    return {s.identifier: s.id for s in sessions if _SESSION.match(s.identifier)}


def run(
    conn: Any,
    store: TextStore,
    ftp: Any,
    *,
    minutes: float = 55,
    only: Sequence[str] = (),
    now: datetime | None = None,
    deadline: bulk.Deadline | None = None,
) -> tuple[int, Counter[str], list[dict[str, str]]]:
    """One run. Returns the run id, its counts and its errors."""
    cursor = load_cursor(conn, SOURCE, TX).value
    kind: RunKind = "live" if cursor.get("dirs") else "backfill"
    run_id = start_run(conn, SOURCE, TX, kind)
    counts: Counter[str] = Counter()
    loader = Loader(
        conn,
        store,
        ftp,
        run_id,
        cursor,
        counts,
        deadline or bulk.Deadline(minutes),
        now or datetime.now(UTC),
    )
    try:
        found = bulk.targets(conn, TX, key)
        held = bulk.sessions(conn, TX)
        ids = session_ids(held)
        # Newest first: every session with a live version, the sessions the targets named when
        # `targets` read every version.
        order = [s.identifier for s in held if s.identifier in ids]
        for i, session in enumerate(order):
            if only and session not in only:
                continue
            if loader.deadline.passed():
                counts["stopped_at_deadline"] = 1
                break
            loader.session(session, found, i < NEWEST, [ids[session]])
        loader.flush()
        save_cursor(conn, SOURCE, TX, Cursor(cursor))
    except Exception as e:
        conn.rollback()
        finish_run(
            conn, run_id, "failed", dict(counts), [*loader.errors, {"ref": "run", "error": str(e)}]
        )
        raise
    finish_run(
        conn, run_id, "partial" if loader.errors else "succeeded", dict(counts), loader.errors
    )
    return run_id, counts, loader.errors


def main(argv: list[str]) -> int:
    args = list(argv)
    minutes = 55.0
    if "--minutes" in args:
        i = args.index("--minutes")
        minutes = float(args[i + 1])
        del args[i : i + 2]
    only = []
    while "--session" in args:
        i = args.index("--session")
        only.append(args[i + 1])
        del args[i : i + 2]
    if args:
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import FtpClient, live_user_agent

    ftp = FtpClient(live_user_agent()).open(HOST)
    conn = connect(normalizer_url())
    try:
        run_id, counts, errors = run(conn, raw_store(), ftp, minutes=minutes, only=only)
    finally:
        ftp.close()
        conn.close()
    print(f"run {run_id} {SOURCE}: {dict(counts)}")
    for error in errors[:50]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
