"""The Texas Legislature Online runner (K-110, decision 0230).

    python -m kestrel_ingest.adapters.tx_tlo.live

Cron starts it every 10 minutes. While a Texas session is current it polls on every start;
out of session, once a day (decision 0149, section 1). Everything comes from the TLC's anonymous
FTP site over one login per run, paced at 1 request per second (`FtpClient`).

For each session it watches (the newest Texas session in `core.sessions`, and any other that
ended within `KEEP_ENDED`), a poll:

1. reads `history_periodic.xml` (today's changes, rewritten about hourly) and `history.xml`
   (yesterday's, rewritten at 2:00 AM) with an MDTM check, so an unchanged list costs one
   command and stores nothing (rule 4). A changed list is stored raw before it is read (rule 3).
2. fetches the history file of every bill a list names with a batch time newer than the one it
   last committed for that bill, stores it raw, and commits it through the normalizer.

The sessions themselves come from the site (K-250, decision 0325): each run lists `/bills/`, and
a session folder newer than every Texas session in `core.sessions` gets its row as soon as one
of its billhistory folders holds a bill file. So 90R (2027) is followed from its first prefiled
bill in November 2026, not from the day Open States adds it. A folder with no bill yet is asked
about again at most once an hour (`sessions.due_probe`).

A session the cursor has not seen yet is first read whole, as a backfill: its change lists are
read for their batch times, then every bill file in its folders. That writes no events and no
deliveries (rule 5), and it saves its place every `CHUNK` bills, so a stopped backfill resumes.
The first run of all is a backfill run.

A bill that fails is retried on the next runs, up to `MAX_ATTEMPTS`. A bill a list names whose
file is gone (the server answers 550) is counted as skipped.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.tx_tlo.parse import (
    FOLDERS,
    HOST,
    SESSION,
    SOURCE,
    TX,
    TZ,
    NotABill,
    bill_path,
    check_path,
    list_url,
    parse_bill,
    parse_change_list,
    session_order,
    session_row,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.fast.sessions import due_probe, ensure_session
from kestrel_ingest.http import FtpClient, FtpSession, live_user_agent
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.tx_tlo.live"
KEEP_ENDED = timedelta(days=45)  # a session that just ended still gets its last actions
SEEN_DAYS = 3  # batch times older than this are forgotten: the lists cover two days
CHUNK = 50  # backfill bills between two cursor saves
MAX_ATTEMPTS = 24


class TloFtp:
    """The runner's fetcher: one FTP login to the TLC host for the whole run."""

    def __init__(self, client: FtpClient) -> None:
        self.client = client
        self._session: FtpSession | None = None

    def _open(self) -> FtpSession:
        if self._session is None:
            self._session = self.client.open(HOST)
        return self._session

    def get(self, url: str, *, last_modified: str | None = None, mdtm: bool = True) -> Any:
        return self._open().get(url, last_modified=last_modified, mdtm=mdtm)

    def list(self, url: str) -> list[str]:
        return self._open().list(url)

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None


def bill_ref(session: str, bill_id: str) -> RawRef:
    return RawRef(SOURCE, f"{session}/{bill_id}", {"session": session, "bill_id": bill_id})


class TexasAdapter:
    """Fetch and parse one bill history file (the `run_refs` interface)."""

    name = SOURCE
    jurisdictions = [TX]

    def __init__(self, client: Any) -> None:
        self.client = client
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> list[RawRef]:  # the runner picks the refs
        raise NotImplementedError

    def next_cursor(self) -> Cursor:
        raise NotImplementedError

    def fetch(self, ref: RawRef) -> RawObject:
        url = f"ftp://{HOST}{bill_path(ref.params['session'], ref.params['bill_id'])}"
        resp = self.client.get(url, mdtm=False)
        if resp.status not in (200, 404):
            raise FetchFailed(f"{url}: {resp.status}")
        return RawObject(ref, (fast.part_of("history", resp),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        part = raw.part("history")
        if part.http_status == 404:  # listed, but the file is gone
            self.skipped.append(f"{raw.ref.key}: no file")
            return []
        try:
            return [parse_bill(part.body, raw.ref.params["session"])]
        except NotABill as e:
            self.skipped.append(str(e))
            return []


def watched_sessions(conn: Any, today: date) -> list[str]:
    """The newest Texas session, and every session that is current or ended within
    KEEP_ENDED. A called session is watched once Open States's session list adds it."""
    cur = conn.cursor()
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s and bill_numbering"
        " and identifier ~ '^[0-9]{2}[R1-9]$'"
        " and (end_date is null or end_date >= %s"
        "  or id = (select id from core.sessions where jurisdiction_id = %s and bill_numbering"
        "   and identifier ~ '^[0-9]{2}[R1-9]$' order by start_date desc nulls last,"
        "   identifier desc limit 1))"
        " order by start_date nulls last, identifier",
        (TX, today - KEEP_ENDED, TX),
    )
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return rows


def known_sessions(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s and bill_numbering"
        " and identifier ~ '^[0-9]{2}[R1-9]$'",
        (TX,),
    )
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return rows


class _Work:
    def __init__(self, ctx: RunContext, state: dict[str, Any], now: datetime) -> None:
        self.ctx = ctx
        self.state = state
        self.now = now
        self.adapter = TexasAdapter(ctx.client)

    def save(self) -> None:
        save_cursor(self.ctx.conn, SOURCE, TX, Cursor(self.state))

    def commit(self, refs: list[RawRef], kind: RunKind, *, quiet: bool) -> set[str]:
        """Fetch, store, parse and commit; returns the keys that failed."""
        if not refs:
            return set()
        result = run_refs(
            self.ctx.conn,
            self.adapter,
            self.ctx.store,
            self.ctx.run_id,
            kind,
            refs,
            timezone=TZ,
            kind_of=(lambda _: "backfill") if quiet else None,
        )
        self.ctx.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.ctx.counts["skipped"] = len(self.adapter.skipped)
        self.ctx.errors.extend(result.errors)
        return {e["ref"] for e in result.errors}

    # --- sessions -------------------------------------------------------------------------

    def discover(self) -> list[str]:
        """Create the row of each session folder newer than every known Texas session that
        holds a bill file. With no Texas session at all, only the newest folder is a candidate.
        Returns the sessions created. The folders are listed at most once an hour."""
        if not due_probe(self.state, "discovered_at", self.now):
            return []
        self.state["discovered_at"] = self.now.isoformat()
        root = f"ftp://{HOST}/bills"
        paths = self.ctx.client.list(root)
        body = "\n".join(sorted(paths)).encode()
        sha = hashlib.sha256(body).hexdigest()
        if sha != self.state.get("root_sha"):  # stored raw when it changes (rule 3)
            part = RawPart("sessions", root + "/", datetime.now(UTC), 200, "text/plain", body)
            self.ctx.sink(RawObject(RawRef(SOURCE, "sessions"), (part,)))
            self.state["root_sha"] = sha
        listed = sorted(
            {c for p in paths if SESSION.match(c := p.rstrip("/").rsplit("/", 1)[-1])},
            key=session_order,
        )
        known = known_sessions(self.ctx.conn)
        if known:
            newest = session_order(max(known, key=session_order))
            fresh = [c for c in listed if session_order(c) > newest]
        else:
            fresh = listed[-1:]
        probed: dict[str, str] = self.state.setdefault("probed", {})
        made: list[str] = []
        for code in fresh:
            if not due_probe(probed, code, self.now):
                continue
            if not self.has_bill(code):
                probed[code] = self.now.isoformat()
                self.ctx.counts["sessions_without_bills"] += 1
                continue
            probed.pop(code, None)
            ensure_state(self.ctx.conn, "tx")
            name, kind, start, end = session_row(code)
            if ensure_session(self.ctx.conn, TX, code, name, kind, start, end):
                self.ctx.counts["sessions_created"] += 1
                made.append(code)
        return made

    def has_bill(self, code: str) -> bool:
        """Whether one of the session's billhistory folders holds a bill file. Stops at the
        first one; the group listing that holds it is stored raw (rule 3)."""
        base = f"ftp://{HOST}/bills/{code}/billhistory"
        for folder in FOLDERS.values():
            for group in self.ctx.client.list(f"{base}/{folder}"):
                files = self.ctx.client.list(f"ftp://{HOST}{group}")
                if any(check_path(f, code) for f in files):
                    part = RawPart(
                        "probe",
                        f"ftp://{HOST}{group}/",
                        datetime.now(UTC),
                        200,
                        "text/plain",
                        "\n".join(sorted(files)).encode(),
                    )
                    self.ctx.sink(RawObject(RawRef(SOURCE, f"{code}/probe"), (part,)))
                    return True
        return False

    # --- change lists ---------------------------------------------------------------------

    def read_lists(self, session: str, st: dict[str, Any]) -> dict[str, str]:
        """Each bill the changed lists name, with its newest batch time ('2025-08-15T10:00')."""
        validators: dict[str, str] = st.setdefault("validators", {})
        named: dict[str, str] = {}
        for daily in (True, False):
            url = list_url(session, daily)
            resp = self.ctx.client.get(url, last_modified=validators.get(url))
            if resp.status == 304:
                self.ctx.counts["lists_unchanged"] += 1
                continue
            if resp.status == 404:  # a session whose lists are not posted yet
                self.ctx.counts["lists_missing"] += 1
                continue
            name = "daily" if daily else "periodic"
            self.ctx.sink(
                RawObject(RawRef(SOURCE, f"{session}/{name}"), (fast.part_of(name, resp),))
            )
            for line in parse_change_list(resp.body):
                bill_id = check_path(line.path, session)
                if bill_id is None or bill_id != line.bill_id:
                    self.ctx.errors.append(
                        {"ref": f"{session}/{line.bill_id}", "error": f"odd path {line.path!r}"}
                    )
                    continue
                stamp = line.stamp.isoformat(timespec="minutes")
                named[bill_id] = max(stamp, named.get(bill_id, ""))
            if resp.last_modified:
                validators[url] = resp.last_modified
            self.ctx.counts["lists_read"] += 1
        return named

    # --- backfill -------------------------------------------------------------------------

    def listing(self, session: str) -> list[str]:
        """Every bill id with a history file in the session's folders, stored raw."""
        base = f"ftp://{HOST}/bills/{session}/billhistory"
        paths: list[str] = []
        for folder in FOLDERS.values():
            for group in self.ctx.client.list(f"{base}/{folder}"):
                paths += self.ctx.client.list(f"ftp://{HOST}{group}")
        part = RawPart(
            "listing",
            base + "/",
            datetime.now(UTC),
            200,
            "text/plain",
            "\n".join(sorted(paths)).encode(),
        )
        self.ctx.sink(RawObject(RawRef(SOURCE, f"{session}/listing"), (part,)))
        ids = []
        for path in paths:
            bill_id = check_path(path, session)
            if bill_id is None:
                self.ctx.counts["listing_skipped"] += 1
            else:
                ids.append(bill_id)
        return sorted(set(ids), key=_order)

    def backfill(self, session: str, st: dict[str, Any]) -> None:
        if "backfill" not in st:
            # The lists first: a change after this point gets a newer batch time, and the next
            # poll fetches it, so nothing between the listing and the last file is missed.
            st["seen"] = self.read_lists(session, st)
            st["backfill"] = {"ids": self.listing(session), "done": 0}
            self.save()
        todo, done = st["backfill"]["ids"], int(st["backfill"]["done"])
        self.ctx.counts["backfill_bills"] += len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + CHUNK]
            for key in self.commit(
                [bill_ref(session, b) for b in chunk], self.ctx.kind, quiet=True
            ):
                self.state.setdefault("retry", {})[key] = {"attempts": 1, "quiet": True}
            done += len(chunk)
            st["backfill"]["done"] = done
            self.save()
        del st["backfill"]
        st["ready"] = True

    # --- live -----------------------------------------------------------------------------

    def live(self, session: str, st: dict[str, Any]) -> None:
        seen: dict[str, str] = st.setdefault("seen", {})
        named = self.read_lists(session, st)
        wanted = {b: s for b, s in named.items() if s > seen.get(b, "")}
        retry: dict[str, dict[str, Any]] = self.state.setdefault("retry", {})
        mine = {
            k.split("/", 1)[1]: bool(v.get("quiet"))
            for k, v in retry.items()
            if k.startswith(f"{session}/")
        }
        loud = sorted(set(wanted) | {b for b, q in mine.items() if not q}, key=_order)
        quiet = sorted({b for b, q in mine.items() if q} - set(loud), key=_order)
        self.ctx.counts["bills"] += len(loud) + len(quiet)
        failed = self.commit([bill_ref(session, b) for b in loud], "live", quiet=False)
        failed |= self.commit([bill_ref(session, b) for b in quiet], "live", quiet=True)
        for bill_id in loud + quiet:
            key = f"{session}/{bill_id}"
            if key in failed:
                entry = retry.get(key, {"quiet": bill_id in quiet})
                entry["attempts"] = int(entry.get("attempts", 0)) + 1
                if entry["attempts"] > MAX_ATTEMPTS:
                    retry.pop(key, None)
                    self.ctx.counts["gave_up"] += 1
                else:
                    retry[key] = entry
                continue
            retry.pop(key, None)
            if bill_id in wanted:
                seen[bill_id] = wanted[bill_id]
        oldest = (self.now.astimezone(ZoneInfo(TZ)) - timedelta(days=SEEN_DAYS)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        st["seen"] = {b: s for b, s in seen.items() if s >= oldest}


def _order(bill_id: str) -> tuple[str, int]:
    kind, _, number = bill_id.partition(" ")
    return kind, int(number) if number.isdigit() else 0


class HistoryProbe:
    """The cheap check of poll mode (decision 0772): FTP MDTM on each watched session's
    `history_periodic.xml` through the same anonymous FTP access the run uses. An unchanged
    file answers 304 after one MDTM command; the first sight of a URL is its baseline."""

    def __init__(self, ftp: Any = None) -> None:
        self._ftp = ftp
        self.sessions: tuple[str, ...] = ()
        self.stamps: dict[str, str] = {}
        self.seen: dict[str, str | None] = {}

    def note(self, sessions: list[str]) -> None:
        fresh = tuple(sessions)
        if fresh != self.sessions:
            self.sessions = fresh

    def __call__(self, client: Any) -> bool:
        if not self.sessions:
            return False
        ftp = self._ftp
        if ftp is None:
            agent = getattr(client, "user_agent", None) or live_user_agent()
            ftp = FtpClient(agent)
            self._ftp = ftp
        session = ftp.open(HOST)
        try:
            changed = False
            for code in self.sessions:
                url = list_url(code, False)
                resp = session.get(url, last_modified=self.stamps.get(url), mdtm=True)
                if resp.status == 304:
                    continue
                if resp.status == 404:
                    self.seen[url] = None
                    continue
                if resp.status != 200:
                    raise FetchFailed(f"{url}: FTP {resp.status}")
                if resp.last_modified:
                    self.stamps[url] = resp.last_modified
                sha = hashlib.sha256(resp.body).hexdigest()
                if url in self.seen and self.seen[url] != sha:
                    changed = True
                self.seen[url] = sha
            return changed
        finally:
            session.close()


def run_live(
    conn: Any,
    client: FtpClient,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[list[str]], None] | None = None,
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    state: dict[str, Any] = dict(load_cursor(conn, SOURCE, TX).value)
    sessions = watched_sessions(conn, today)
    if note is not None:
        note(sessions)
    held: dict[str, dict[str, Any]] = state.setdefault("sessions", {})
    session = fast.in_session(conn, TX, today) or fast.prefiling(conn, TX, today)
    due = fast.is_due(
        has_cursor=bool(held),
        backfill_open=any(not held.get(s, {}).get("ready") for s in sessions),
        checked_at=state.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("tx-tlo"),
    )
    if not due:
        return None
    kind: RunKind = "live" if held else "backfill"
    ftp = TloFtp(client)

    def work(ctx: RunContext) -> None:
        job = _Work(ctx, state, now)
        try:
            if job.discover():
                sessions[:] = watched_sessions(ctx.conn, today)
                if note is not None:
                    note(sessions)
            for code in sessions:
                st = held.setdefault(code, {})
                if st.get("ready"):
                    job.live(code, st)
                else:
                    job.backfill(code, st)
                job.save()
        finally:
            ftp.close()
        for code in [c for c in held if c not in sessions]:  # no longer watched
            held.pop(code)
        state["checked_at"] = now.isoformat()
        job.save()

    return fast.run_cycle(
        conn,
        CountingClient(ftp),
        store,
        source=SOURCE,
        jurisdiction_id=TX,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def main(argv: list[str]) -> int:
    probe = HistoryProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: run_live(
            conn, FtpClient(client.user_agent), store, note=probe.note
        ),
        probe=probe,
        jurisdiction_id=TX,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
