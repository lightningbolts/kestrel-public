"""The Texas witness list runner (K-469, decision 0522).

    python -m kestrel_ingest.adapters.tx_witness.live
    python -m kestrel_ingest.adapters.tx_witness.live --backfill 89R

Cron starts it every hour. A run reads the witness lists of the Texas sessions the bill adapter
watches (`tx_tlo.live.watched_sessions`: the newest session, and any that ended within 45 days);
`--backfill <session>` reads one named session instead, such as one that ended long ago. All of
it comes from the TLC's anonymous FTP site over one login, one paced command a second (rules 12
and 13, decision 0230).

* **Listing.** The FTP LIST of a folder gives each entry's time and size. A run lists the
  session's `witlistbill/html` folder and its type folders, then each group folder whose time or
  size changed since the last run, or that holds a list whose bill Kestrel lacked. A listing is
  stored raw when it differs from the last one stored (rule 3).
* **Reading.** A file whose listed time or size changed is fetched, stored raw (rule 3), parsed,
  and written through `testimony.store`: its hearings, the bill's item at each, and the item's
  organizations and individual counts, replaced exactly. The same list again writes nothing
  (rule 4). A list whose bill Kestrel does not hold yet is not fetched; it waits in the cursor
  and is read once the bill arrives.
* **Names.** The parser drops every person's name before anything is written (rule 11). Only
  the raw page in R2 holds names (decision 0522).
* **Runs.** A session the cursor has not finished is read as a backfill, and so is every
  `--backfill` run; neither records an event (rule 5). The sessions already read have a live run of
  their own first, so a new session's first load never silences them (K-1041, decision 0911).
* **Events.** A live run records `testimony.added` for organizations new to an item. A list that
  waited for its bill, or could not be written on a session's first load, is history when it is
  first written: it stays in the cursor's `quiet` until then, and records none.
* **Budget.** The cursor is saved after each group folder; a backfill stops at its first saved
  cursor after `KESTREL_BACKFILL_SECONDS` (default 900, 0 for no limit) and the next start goes
  on from there.
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.tx_tlo.live import TloFtp, watched_sessions
from kestrel_ingest.adapters.tx_tlo.text import Entry, entries
from kestrel_ingest.adapters.tx_witness.parse import (
    HOST,
    SESSION,
    SOURCE,
    TX,
    TZ,
    FileName,
    Hearing,
    NotAWitnessList,
    file_name,
    is_group,
    parse_witness_list,
    tally,
)
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.http import FtpClient, live_user_agent
from kestrel_ingest.lease import LeasedConnection, OutOfTime
from kestrel_ingest.orgs import OrgMatcher
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.committee_refs import load_committees
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.testimony.store import ItemRecord, OrgRow, drop_items, write_item

MODULE = "kestrel_ingest.adapters.tx_witness.live"
FTP = f"ftp://{HOST}"


class WitnessFtp(TloFtp):
    """The bill adapter's one-login client, with the LIST that gives times and sizes."""

    def dir_lines(self, url: str) -> list[str]:
        result: list[str] = self._open().dir_lines(url)
        return result


def root(session: str) -> str:
    return f"/bills/{session}/witlistbill/html"


def hearing_key(session: str, h: Hearing) -> str:
    """'tx-witness/89R/H/ways-means/2025-03-03T10:00': one meeting, shared by its bills."""
    side = "H" if h.chamber_id.endswith("lower") else "S"
    slug = re.sub(r"[^a-z0-9]+", "-", h.committee.lower()).strip("-")
    when = h.starts_at.astimezone(ZoneInfo(TZ)).strftime("%Y-%m-%dT%H:%M")
    return f"{SOURCE}/{session}/{side}/{slug}/{when}"


def chamber_prefix(session: str, f: FileName) -> str:
    return f"{SOURCE}/{session}/{'H' if f.chamber_id.endswith('lower') else 'S'}/"


def session_bills(conn: Any, session: str) -> tuple[str | None, dict[str, str]]:
    """The session's id and its bills by identifier ('HB 2')."""
    cur = conn.cursor()
    cur.execute(
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        (TX, session),
    )
    row = cur.fetchone()
    if row is None:
        conn.commit()
        return None, {}
    cur.execute(
        "select bill_type || ' ' || base_number, id::text from core.bills"
        " where session_id = %s and removed_at is null",
        (row[0],),
    )
    bills = {str(r[0]): str(r[1]) for r in cur.fetchall()}
    conn.commit()
    return str(row[0]), bills


class _Walk:
    """One session's folders in one run."""

    def __init__(self, ctx: RunContext, ftp: Any, session: str, st: dict[str, Any]) -> None:
        self.ctx, self.ftp, self.session, self.st = ctx, ftp, session, st
        self.listed: dict[str, str] = st.setdefault("listed", {})  # URL -> listing sha
        self.dirs: dict[str, str] = st.setdefault("dirs", {})  # group path -> marker
        self.files: dict[str, str] = st.setdefault("files", {})  # file path -> marker
        self.waiting: dict[str, str] = st.setdefault("waiting", {})  # path -> bill, no bill yet
        # Lists whose first writing is history: path -> why. `waiting` in a cursor from before this
        # key existed counts too.
        self.quiet: dict[str, str] = st.setdefault("quiet", {})
        for path in self.waiting:
            self.quiet.setdefault(path, "waiting")
        self.matcher = OrgMatcher(SOURCE)
        self.session_id: str | None = None
        self.bills: dict[str, str] = {}
        self.committees: list[Any] = []

    def save(self, state: dict[str, Any]) -> None:
        save_cursor(self.ctx.conn, SOURCE, TX, Cursor(state))

    def listing(self, path: str) -> list[Entry]:
        url = FTP + path + "/"
        lines = self.ftp.dir_lines(FTP + path)
        body = ("\r\n".join(lines) + "\r\n").encode("utf-8") if lines else b""
        sha = hashlib.sha256(body).hexdigest()[:16]
        if self.listed.get(url) != sha:
            part = RawPart("listing", url, datetime.now(UTC), 200, "text/plain", body)
            self.ctx.sink(RawObject(RawRef(SOURCE, url), (part,)))
            self.listed[url] = sha
        self.ctx.counts["listings"] += 1
        return entries(lines)

    def walk(self, state: dict[str, Any]) -> bool:
        """Read every changed list. True when the session's folders were read to the end with
        nothing failed. A list waiting for its bill does not hold the session back: its group
        is listed again on every run until the bill arrives."""
        self.session_id, self.bills = session_bills(self.ctx.conn, self.session)
        if self.session_id is None:
            self.ctx.errors.append({"ref": self.session, "error": "no such Texas session"})
            return False
        cur = self.ctx.conn.cursor()
        self.committees = load_committees(cur, TX, self.session_id)
        self.ctx.conn.commit()
        clean = True
        base = root(self.session)
        for kind in self.listing(base):
            if not kind.folder:
                continue
            for group in self.listing(f"{base}/{kind.name}"):
                if not group.folder or not is_group(group.name):
                    continue
                path = f"{base}/{kind.name}/{group.name}"
                waits = any(p.startswith(path + "/") for p in self.waiting)
                if self.dirs.get(path) == group.marker and not waits:
                    continue
                if self.group(path):
                    self.dirs[path] = group.marker
                else:
                    self.dirs.pop(path, None)
                    clean = False
                self.save(state)
        return clean

    def group(self, path: str) -> bool:
        """Read a group's new and changed lists. True when none failed."""
        ok = True
        for f in self.listing(path):
            if f.folder:
                continue
            fpath = f"{path}/{f.name}"
            name = file_name(f.name)
            if name is None:
                self.ctx.counts["other_files"] += 1
                continue
            if self.files.get(fpath) == f.marker and fpath not in self.waiting:
                continue
            bill_id = self.bills.get(name.bill_id)
            if bill_id is None:
                self.waiting[fpath] = name.bill_id
                self.quiet[fpath] = "waiting"
                self.ctx.counts["waiting_for_bill"] += 1
                continue
            if self.ctx.kind == "backfill":
                self.quiet[fpath] = "first load"  # until it is written
            if self.read(fpath, name, bill_id):
                self.files[fpath] = f.marker
                self.waiting.pop(fpath, None)
            else:
                ok = False  # a list that waited goes on waiting, so its group is listed again
        return ok

    def read(self, fpath: str, name: FileName, bill_id: str) -> bool:
        resp = self.ftp.get(FTP + fpath, mdtm=False)
        if resp.status == 404:  # listed, then gone
            self.ctx.counts["gone"] += 1
            return True
        if resp.status != 200:
            self.ctx.errors.append({"ref": fpath, "error": f"FTP {resp.status}"})
            return False
        ref = RawRef(SOURCE, f"{self.session}/{fpath.rsplit('/', 1)[-1]}")
        ids = self.ctx.sink(RawObject(ref, (fast.part_of("list", resp),)))
        self.ctx.counts["lists_read"] += 1
        try:
            wl = parse_witness_list(resp.body)
            if wl.bill_id != name.bill_id:
                raise NotAWitnessList(f"the list names {wl.bill_id}, the file {name.bill_id}")
            if any(h.chamber_id != name.chamber_id for h in wl.hearings):
                raise NotAWitnessList("a hearing in the other chamber")
        except NotAWitnessList as e:
            # Kept as read: the same file is not fetched again until it changes.
            self.ctx.errors.append({"ref": fpath, "error": str(e)})
            return True
        conn = self.ctx.conn
        cur = conn.cursor()
        keys: set[str] = set()
        try:
            for h in wl.hearings:
                key = hearing_key(self.session, h)
                keys.add(key)
                t = tally(h)
                record = ItemRecord(
                    hearing_key=key,
                    jurisdiction_id=TX,
                    session_id=str(self.session_id),
                    chamber_id=h.chamber_id,
                    committee=h.committee,
                    starts_at=h.starts_at,
                    item_key=name.bill_id,
                    bill_id=bill_id,
                    orgs=tuple(
                        OrgRow(o.name, o.normalized, o.position, o.mode, o.people) for o in t.orgs
                    ),
                    individuals=t.individuals,
                )
                self.ctx.counts.update(
                    write_item(
                        cur,
                        self.matcher,
                        record,
                        self.committees,
                        raw_object_id=ids.get("list"),
                        run_id=self.ctx.run_id,
                        events_source=(
                            "tx-witness"
                            if self.ctx.kind == "live" and fpath not in self.quiet
                            else None
                        ),
                    )
                )
            removed = drop_items(
                cur,
                key_prefix=chamber_prefix(self.session, name),
                item_key=name.bill_id,
                keep=keys,
                now=self.ctx.now,
            )
            self.ctx.counts["items_removed"] += removed
            conn.commit()
            self.quiet.pop(fpath, None)
        except Exception as e:
            conn.rollback()
            self.matcher.forget()
            self.ctx.errors.append({"ref": fpath, "error": f"{type(e).__name__}: {e}"})
            return False
        return True


def run_all(
    conn: Any,
    client: FtpClient,
    store: RawStore,
    *,
    now: datetime | None = None,
    backfill: str | None = None,
) -> Iterator[RunResult]:
    """One start's runs: a live run of the sessions already read, then a backfill of the ones a
    first load has not finished (K-1041). Each is its own run, so its own kind."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    state: dict[str, Any] = dict(load_cursor(conn, SOURCE, TX).value)
    held: dict[str, dict[str, Any]] = state.setdefault("sessions", {})
    parts: list[tuple[RunKind, list[str]]]
    if backfill is not None:
        if not SESSION.match(backfill):
            raise ValueError(f"not a Texas session code: {backfill!r}")
        parts = [("backfill", [backfill])]
    else:
        watched = watched_sessions(conn, today)
        ready = [s for s in watched if held.get(s, {}).get("ready")]
        parts = [("live", ready), ("backfill", [s for s in watched if s not in ready])]
        if not watched:  # nothing to read is still a run, as the health check expects
            parts = [("live", [])]
    for kind, sessions in parts:
        if sessions or len(parts) == 1:
            yield _run(conn, client, store, kind, sessions, state, now=now, today=today)


def _run(
    conn: Any,
    client: FtpClient,
    store: RawStore,
    kind: RunKind,
    sessions: list[str],
    state: dict[str, Any],
    *,
    now: datetime,
    today: date,
) -> RunResult:
    held = state["sessions"]
    ftp = WitnessFtp(client)
    counting = CountingClient(ftp)

    def work(ctx: RunContext) -> None:
        try:
            for code in sessions:
                st = held.setdefault(code, {})
                if _Walk(ctx, counting, code, st).walk(state):
                    st["ready"] = True
                st["checked_at"] = now.isoformat()
                save_cursor(ctx.conn, SOURCE, TX, Cursor(state))
        finally:
            ftp.close()

    return fast.run_cycle(
        conn,
        counting,
        store,
        source=SOURCE,
        jurisdiction_id=TX,
        kind=kind,
        now=now,
        today=today,
        session=fast.in_session(conn, TX, today),
        work=work,
    )


def run(
    conn: Any,
    client: FtpClient,
    store: RawStore,
    *,
    now: datetime | None = None,
    backfill: str | None = None,
) -> RunResult:
    """Every run of one start; returns the last."""
    return list(run_all(conn, client, store, now=now, backfill=backfill))[-1]


# K-762 (decision 0726): no poll probe. The witness lists are a multi-level folder listing, not
# one cheap check, and the run is hourly. It keeps its hourly cron line.
def main(argv: list[str]) -> int:
    backfill: str | None = None
    if argv[:1] == ["--backfill"] and len(argv) == 2:
        backfill = argv[1]
    elif argv:
        print(f"usage: python -m {MODULE} [--backfill <session>]", file=sys.stderr)
        return 2
    agent = live_user_agent()
    url = fast.normalizer_url()
    conn = LeasedConnection(lambda: connect(url))
    try:
        for result in run_all(conn, FtpClient(agent), fast.raw_store(), backfill=backfill):
            _report(result)
    except OutOfTime as stop:
        print(f"{SOURCE}: backfill stopped for time; the next start resumes it")
        _report(stop.result)
    finally:
        conn.close()
    return 0


def _report(result: RunResult) -> None:
    print(f"run {result.run_id} {SOURCE}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")


if __name__ == "__main__":
    # Run the imported module's main, not this __main__ copy, so its classes are the ones the
    # other modules raise and check (the K-468 link_fill failure, PR 570).
    import importlib

    sys.exit(importlib.import_module(MODULE).main(sys.argv[1:]))
