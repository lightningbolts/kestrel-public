"""Read the fiscal notes of Texas, Utah, Wyoming, and Maine (K-224, decision 0301).

    python -m kestrel_ingest.fiscal.states_live --source tx-lbb [--session 89R] [--limit N]
    python -m kestrel_ingest.fiscal.states_live --source ut-lfa|wy-lso|me-ofpr [...]

Each source and session read is one ingest.runs row. Every fetch is stored with its
ingest.raw_objects row before it is parsed (rule 3), at 1 request per second per host with the
bot User-Agent (rules 12 and 13), and a note whose fields hash the same writes nothing (rule 4).

* Texas (LBB): one note per bill version, on the Legislature's FTP site, the host the Texas
  adapter reads. A run lists `/bills/<session>/fiscalNotes/HTML/<folder>/<group>/` and reads the
  files not stored yet, up to --limit.
* Utah (LFA): one note per bill, the newest, at `pf.utleg.gov`. Wyoming (LSO): one note per bill,
  in the bill's record on `api.wyoleg.gov`, the Wyoming adapter's API. Maine (OFPR): one note per
  version, linked from the bill's page on `legislature.maine.gov`. A run checks, per stored bill,
  those never checked, changed since their last check, or not checked for RECHECK_DAYS, up to
  --limit bills.

Backfill silence (rule 5). A session is read as a backfill, writing notes but no events, until a
run finds nothing left to read beyond its limit. The cursor in ingest.cursors then holds the day
of that first complete read. After it, a new note gets one fiscal_note.added event, unless its
printed date is before that day or more than RECENT_DAYS before the run.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.rawstore import RawStore, object_key, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.fiscal import store
from kestrel_ingest.fiscal.state_notes import StateNote, parse_me, parse_tx, parse_ut, parse_wy
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import record_fiscal_note_added
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

DEFAULT_LIMIT = 400
RECENT_DAYS = 3
RECHECK_DAYS = 7


class Client(Protocol):
    def get(self, url: str) -> Response: ...


@dataclass(frozen=True)
class Source:
    name: str  # core.fiscal_note_packages.source
    adapter: str  # ingest.runs.adapter
    state: str
    tz: str

    @property
    def jurisdiction(self) -> str:
        return f"ocd-jurisdiction/country:us/state:{self.state}/government"


SOURCES = {
    s.name: s
    for s in (
        Source("tx-lbb", "tx-lbb-fiscal-notes", "tx", "America/Chicago"),
        Source("ut-lfa", "ut-lfa-fiscal-notes", "ut", "America/Denver"),
        Source("wy-lso", "wy-lso-fiscal-notes", "wy", "America/Denver"),
        Source("me-ofpr", "me-ofpr-fiscal-notes", "me", "America/New_York"),
    )
}


@dataclass(frozen=True)
class Found:
    """One note to read: its key, the bill, and where it is."""

    source_key: str
    bill_id: str
    url: str  # what is fetched
    link: str  # what the panel links to
    version: str = ""


@dataclass
class Read:
    """What a session read found: the notes due, and whether more are due beyond the limit."""

    due: list[Found]
    more: bool


# --- Texas --------------------------------------------------------------------------------------

TX_HOST = "ftp.legis.state.tx.us"
TX_FOLDERS = {
    "HB": "house_bills",
    "SB": "senate_bills",
    "HJR": "house_joint_resolutions",
    "SJR": "senate_joint_resolutions",
}
_TX_FILE = re.compile(r"/([A-Z]+)(\d{5})([A-Z])\.HTM$", re.I)


class TxFtp:
    """The FTP session as the runner's client: a note file is read once, so no MDTM."""

    def __init__(self, session: Any) -> None:
        self.session = session

    def get(self, url: str) -> Response:
        resp: Response = self.session.get(url, mdtm=False)
        return resp

    def list(self, url: str) -> list[str]:
        names: list[str] = self.session.list(url)
        return names


def tx_notes(conn: Any, run: Run, ftp: Any, raw_store: RawStore, session: str,
             limit: int) -> Read:  # fmt: skip
    """The session's note files not stored yet, from the FTP listing (stored raw first)."""
    base = f"ftp://{TX_HOST}/bills/{session}/fiscalNotes/HTML"
    paths: list[str] = []
    for folder in TX_FOLDERS.values():
        for group in ftp.list(f"{base}/{folder}"):
            paths += ftp.list(f"ftp://{TX_HOST}{group}")
    record_raw(conn, raw_store, run.id, run.adapter, base + "/", "\n".join(sorted(paths)).encode(),
               200, "text/plain")  # fmt: skip
    conn.commit()
    run.counts["listed"] += len(paths)
    cur = conn.cursor()
    stored = _stored_keys(cur, "tx-lbb", f"{session}/")
    due: list[Found] = []
    for path in sorted(paths):
        m = _TX_FILE.search(path)
        if not m:
            continue
        key = f"{session}/{m.group(1).upper()}{m.group(2)}{m.group(3).upper()}"
        if key in stored:
            continue
        bill_id = store.find_state_bill(cur, SOURCES["tx-lbb"].jurisdiction, session,
                                        m.group(1).upper(), int(m.group(2)))  # fmt: skip
        if bill_id is None:
            run.counts["no_bill"] += 1
            continue
        url = f"ftp://{TX_HOST}{path}"
        due.append(Found(key, bill_id, url, url, m.group(3).upper()))
    return Read(due[:limit], len(due) > limit)


# --- Per-bill sources ---------------------------------------------------------------------------


def ut_session_code(identifier: str) -> str:
    """'2026' -> '2026GS' (the general session); '2025S1' stays."""
    return f"{identifier}GS" if identifier.isdigit() else identifier


def ut_url(session: str, bill_type: str, number: int) -> str:
    return (
        f"https://pf.utleg.gov/public-web/sessions/{ut_session_code(session)}"
        f"/fiscal-notes/{bill_type}{number:04d}.fn.html"
    )


def wy_url(session: str, bill_type: str, number: int) -> str:
    return (
        f"https://api.wyoleg.gov/v1/odata/BillReferences?year={session}"
        f"&billNumber={bill_type}{number:04d}&select=bill,year,fiscalNote,fiscalNoteHTML"
    )


def me_url(session: str, number: int) -> str:
    return f"https://legislature.maine.gov/legis/bills/display_ps.asp?LD={number}&snum={session}"


_ME_NOTE = re.compile(r"/fiscalnotes/(FN\d+)\.htm$", re.I)


def me_note_links(page: bytes, base: str) -> list[tuple[str, str]]:
    """(note id, URL) of each HTML fiscal note a Maine bill page links, in order."""
    out: list[tuple[str, str]] = []
    for href in re.findall(rb'href="([^"]+)"', page):
        url = urljoin(base, href.decode("latin-1"))
        m = _ME_NOTE.search(url)
        if m and m.group(1).upper() not in {k for k, _ in out}:
            out.append((m.group(1).upper(), url))
    return out


def _stored_keys(cur: Any, source: str, prefix: str) -> set[str]:
    cur.execute(
        "select source_key from core.fiscal_note_packages where source = %s and source_key like %s",
        (source, prefix.replace("%", r"\%") + "%"),
    )
    return {str(r[0]) for r in cur.fetchall()}


def due_bills(cur: Any, source: Source, session: str, url: Callable[[str, int], str],
              limit: int, now: datetime) -> tuple[list[tuple[str, str]], bool]:  # fmt: skip
    """(bill id, check URL) of the session's bills due a check: never checked first, then those
    changed since their last check, then those not checked for RECHECK_DAYS."""
    cur.execute(
        "select b.id::text, b.bill_type, b.base_number, b.changed_at from core.bills b"
        " join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and s.identifier = %s and b.removed_at is null"
        " order by b.bill_type, b.base_number",
        (source.jurisdiction, session),
    )
    bills = [(str(i), url(t, int(n)), c) for i, t, n, c in cur.fetchall()]
    checked = store.last_checked(cur, [u for _, u, _ in bills])
    stale = now - timedelta(days=RECHECK_DAYS)
    ranked: list[tuple[int, Any, str, str]] = []
    for bill_id, u, changed in bills:
        last = checked.get(u)
        if last is None:
            ranked.append((0, 0, bill_id, u))
        elif changed > last:
            ranked.append((1, -changed.timestamp(), bill_id, u))
        elif last < stale:
            ranked.append((2, last.timestamp(), bill_id, u))
    ranked.sort()
    return [(b, u) for _, _, b, u in ranked[:limit]], len(ranked) > limit


# --- The run ------------------------------------------------------------------------------------


def _fetch(conn: Any, run: Run, client: Any, raw_store: RawStore, url: str) -> Any:
    """Fetch and store one URL before anything parses it. None when the fetch failed."""
    try:
        resp = client.get(url)
    except Exception as err:  # one bad fetch must not stop the run; it is due again next run
        run.error(url, f"{type(err).__name__}: {err}")
        return None
    raw = record_raw(conn, raw_store, run.id, run.adapter, url, resp.body, resp.status,
                     resp.media_type)  # fmt: skip
    conn.commit()
    run.counts["fetched"] += 1
    if resp.status not in (200, 404):
        run.error(url, f"HTTP {resp.status}")
        return None
    return resp, raw


def _store_note(conn: Any, run: Run, source: Source, found: Found, note: StateNote, raw: Any,
                silent_before: date | None, day: date) -> None:  # fmt: skip
    cur = conn.cursor()
    title = note.notes.notes[0].agency if note.notes.notes else source.name
    package_id, outcome = store.upsert_source_package(
        cur, source=source.name, source_key=found.source_key, bill_id=found.bill_id,
        version_key=note.version or found.version, title=title, published_on=note.published_on,
        url=found.link, raw_object_id=raw.id, run_id=run.id,
    )  # fmt: skip
    run.counts[outcome] += 1
    status = store.set_notes(cur, package_id, note.notes, raw.id, object_key(raw.sha256.hex()),
                             run.id, anchor=False)  # fmt: skip
    run.counts[f"note_{status}"] += 1
    on = note.published_on or day
    if outcome == "added" and not run.is_backfill and silent_before is not None:
        if on < silent_before:
            run.counts["history"] += 1
        else:
            payload = {"package_id": package_id, "source": source.name,
                       "version_key": note.version or found.version, "url": found.link}  # fmt: skip
            event = record_fiscal_note_added(cur, found.bill_id, package_id, on, payload, run.id,
                                             source=source.name)  # fmt: skip
            run.counts["events"] += event is not None


def read_session(conn: Any, run: Run, source: Source, client: Any, raw_store: RawStore,
                 session: str, limit: int, silent_before: date | None, day: date,
                 now: datetime) -> bool:  # fmt: skip
    """Read one session's due notes. Returns whether more are due beyond the limit."""
    cur = conn.cursor()
    if source.name == "tx-lbb":
        found = tx_notes(conn, run, client, raw_store, session, limit)
        for f in found.due:
            got = _fetch(conn, run, client, raw_store, f.url)
            if got is None:
                continue
            resp, raw = got
            with run.item(f.url):
                if resp.status == 200:
                    _store_note(conn, run, source, f, parse_tx(resp.body, f.version), raw,
                                silent_before, day)  # fmt: skip
            conn.commit()
        return found.more

    if source.name == "me-ofpr":
        bills, more = due_bills(cur, source, session, lambda _t, n: me_url(session, n), limit, now)
    elif source.name == "ut-lfa":
        bills, more = due_bills(cur, source, session, lambda t, n: ut_url(session, t, n), limit,
                                now)  # fmt: skip
    else:
        bills, more = due_bills(cur, source, session, lambda t, n: wy_url(session, t, n), limit,
                                now)  # fmt: skip
    run.counts["bills_due"] += len(bills)
    me_stored: set[str] | None = (
        _stored_keys(cur, source.name, f"{session}/") if source.name == "me-ofpr" else None
    )
    for bill_id, url in bills:
        got = _fetch(conn, run, client, raw_store, url)
        if got is None:
            continue
        resp, raw = got
        if resp.status == 404:
            run.counts["no_note"] += 1
            continue
        if source.name == "me-ofpr":
            _read_me_bill(
                conn,
                run,
                source,
                client,
                raw_store,
                session,
                bill_id,
                resp.body,
                url,
                silent_before,
                day,
                stored=me_stored,
            )
            continue
        with run.item(url):
            if source.name == "ut-lfa":
                key = f"{ut_session_code(session)}/{url.rsplit('/', 1)[1].split('.')[0]}"
                _store_note(conn, run, source, Found(key, bill_id, url, url), parse_ut(resp.body),
                            raw, silent_before, day)  # fmt: skip
            elif source.name == "wy-lso":
                data = json.loads(resp.body)
                html, pdf = data.get("fiscalNoteHTML"), data.get("fiscalNote")
                if not html:
                    run.counts["no_note"] += 1
                    continue
                link = "https://wyoleg.gov/" + pdf.lstrip("/") if pdf else url
                key = f"{session}/{data.get('bill')}"
                _store_note(conn, run, source, Found(key, bill_id, url, link), parse_wy(html), raw,
                            silent_before, day)  # fmt: skip
        conn.commit()
    return more


def _read_me_bill(
    conn: Any,
    run: Run,
    source: Source,
    client: Any,
    raw_store: RawStore,
    session: str,
    bill_id: str,
    page: bytes,
    url: str,
    silent_before: date | None,
    day: date,
    stored: set[str] | None = None,
) -> None:
    links = me_note_links(page, url)
    if not links:
        run.counts["no_note"] += 1
        return
    known = (
        stored if stored is not None else _stored_keys(conn.cursor(), source.name, f"{session}/")
    )
    for note_id, note_url in links:
        key = f"{session}/{note_id}"
        if key in known:
            continue
        got = _fetch(conn, run, client, raw_store, note_url)
        if got is None or got[0].status != 200:
            continue
        resp, raw = got
        with run.item(note_url):
            _store_note(conn, run, source, Found(key, bill_id, note_url, note_url),
                        parse_me(resp.body), raw, silent_before, day)  # fmt: skip
        known.add(key)
        conn.commit()


def run_session(conn: Any, source: Source, client: Any, raw_store: RawStore, session: str, *,
                limit: int = DEFAULT_LIMIT, now: datetime | None = None) -> Run:  # fmt: skip
    """One source and session read. Returns the finished run."""
    now = now or datetime.now(UTC)
    day = now.astimezone(ZoneInfo(source.tz)).date()
    cursor = load_cursor(conn, source.adapter, source.jurisdiction)
    seen: dict[str, Any] = dict(cursor.value.get("sessions", {}))
    first = seen.get(session, {}).get("first_read_on")
    first_read = date.fromisoformat(first) if first else None
    run = Run(conn, source.adapter, "live" if first_read else "backfill", source.jurisdiction)
    conn.commit()
    silent_before = None if first_read is None else max(first_read, day - timedelta(RECENT_DAYS))
    status = None
    try:
        more = read_session(conn, run, source, client, raw_store, session, limit, silent_before,
                            day, now)  # fmt: skip
        if first_read is None and not more and not run.errors:
            seen[session] = {"first_read_on": day.isoformat()}
            save_cursor(conn, source.adapter, source.jurisdiction,
                        Cursor({**cursor.value, "sessions": seen}))  # fmt: skip
        run.counts["more_due"] += int(more)
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        if not isinstance(err, Exception):
            raise
    finally:
        run.finish(status)
        conn.commit()
    return run


def current_sessions(cur: Any, source: Source, today: date) -> list[str]:
    """The sessions a run reads by default: those that started within the last two years, with
    their own bill numbers (a Texas special session numbers its own bills)."""
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s and bill_numbering"
        " and start_date >= %s order by start_date desc",
        (source.jurisdiction, today - timedelta(days=730)),
    )
    return [str(r[0]) for r in cur.fetchall()]


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.fiscal.states_live")
    parser.add_argument("--source", required=True, choices=sorted(SOURCES))
    parser.add_argument("--session", action="append", help="'89R'; default: the recent ones")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args(list(argv) if argv is not None else None)

    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store
    from kestrel_ingest.fiscal.rollup import write_sessions
    from kestrel_ingest.http import FtpClient, PoliteClient, live_user_agent

    source = SOURCES[args.source]
    conn = connect()
    raw_store = default_store()
    ftp = None
    try:
        if source.name == "tx-lbb":
            ftp = FtpClient(live_user_agent()).open(TX_HOST)
            client: Any = TxFtp(ftp)
        else:
            client = PoliteClient(live_user_agent())
        sessions = args.session or current_sessions(
            conn.cursor(), source, datetime.now(ZoneInfo(source.tz)).date()
        )
        worst = 0
        for session in sessions:
            run = run_session(conn, source, client, raw_store, session, limit=args.limit)
            print(f"run {run.id} {source.adapter} {session} ({run.kind}): {dict(run.counts)}"
                  f" errors={len(run.errors)}", flush=True)  # fmt: skip
            for e in run.errors[:20]:
                print(f"  {e['where']}: {e['message']}", file=sys.stderr)
            worst = max(worst, 1 if run.errors else 0)
        print(f"fiscal_rollup_lines={write_sessions(conn)}", flush=True)
        return worst
    finally:
        if ftp is not None:
            ftp.close()
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
