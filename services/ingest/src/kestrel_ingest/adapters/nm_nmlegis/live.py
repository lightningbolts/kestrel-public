"""The New Mexico Legislature fast adapter's live runner (K-147, sections 2 and 5, decision 0382).

    python -m kestrel_ingest.adapters.nm_nmlegis.live

Cron starts it every 15 minutes under `flock -n` (infra/cron/crontab). It reads the Legislature's
own pages (`endpoints`) and is New Mexico's primary source for its regular sessions; the Open
States runner stays as the backstop and keeps the special sessions (decision 0014). Each start
does one of:

* **Backfill.** With no cursor, the run lists every measure of the tracked sessions and reads
  each one's page and roll calls as a backfill run: no events and no deliveries (AGENTS.md rule
  5). Progress is saved every `BACKFILL_CHUNK` measures, so a stopped backfill resumes.
* **Live run** (`ingest.runs.kind` 'live', so events fire), on every start while a dated New
  Mexico `core.sessions` row covers today; out of session at the idle pace (`fast.is_due`,
  decision 0461), which is the cron's 15 minutes.

The tracked sessions are New Mexico's `core.sessions` rows named by a year ('2026') from this
year or last year: the Governor acts for twenty days after the session ends. The Open States
backstop creates each row with its dates.

**The change list** is the Legislation Listing (decision 0382): a GET for the search form, then
one postback per tracked year that returns every measure of the session with its coded action
string, about 1.8 MB. The page's frame carries a view state that changes on every request, so the
runner hashes only the result table (`listing.grid_bytes`). When it is the table last stored,
nothing is stored and nothing is parsed (rule 4). Otherwise the answer is stored raw (rule 3),
then parsed, and each measure whose row (title, action string) changed, or is new, has its page
read. The search form is the postback's request token, not data, and is not stored.

**Two folder listings** a year (`endpoints.FOLDERS`) wake what the action string can miss: a roll
call PDF posted after its action, and the final version posted after the session. Each listing's
lines carry a modified time and size; a new or changed line wakes the measure the file names. A
roll call filed by number ('010.084.PDF') is read once to learn its measure, and the answer is
kept (`State.numbered`).

A measure read is its page plus each roll call PDF filed for it, as one raw object. The page is
reduced to a digest of what the parser reads (`parse.page_digest`), combined with the folder
stamps of its roll calls. When that is the digest last committed, nothing is fetched beyond the
page, stored, parsed or committed (rule 4, as K-274 did for Idaho).

Each run also re-reads a few measures (`ROTATE_IN_SESSION`, or `ROTATE_OUT_OF_SESSION` on the
first run of a Mountain day out of session, `State.rotated_on`): first those whose row changed
in the last `LOOKBACK`, then those of a session open today, the longest unread first. A
measure that fails stays in `retry`, and a run retries at most `RETRY_PER_RUN` of them, fewest
attempts first.

Between sessions (K-419, decision 0477) every other start is the cheap check alone: the form,
one postback a tracked year and its two folder listings (7 requests for two years), and only the
measures they name. Nothing is stored when the tables and listings are the ones last stored.

Every measure goes through the shared committer (`pipeline.runner.run_refs`), which stores each
payload with an `ingest.raw_objects` row before it parses it. When a page's shape is not the one
`parse` knows, the run stops as failed with that error and saves no cursor.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.nm_nmlegis import endpoints, hearings
from kestrel_ingest.adapters.nm_nmlegis.listing import (
    NM,
    SOURCE,
    TZ,
    ListRow,
    ShapeChanged,
    file_bill,
    form_fields,
    grid_bytes,
    parse_folder,
    parse_list,
)
from kestrel_ingest.adapters.nm_nmlegis.parse import page_digest, parse_bill
from kestrel_ingest.adapters.nm_nmlegis.votes import parse_roll_call
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

LOOKBACK = timedelta(days=3)  # a measure whose row changed this recently is rotated first
ROTATE_IN_SESSION = 10  # measures re-read on each in-session run whatever the list says
ROTATE_OUT_OF_SESSION = 50  # and on the daily run out of session
RETRY_LIMIT = 10  # runs a failing measure is retried before the run reports it and drops it
RETRY_PER_RUN = 10  # failed measures a run retries (each queue); the rest wait for the next run
BACKFILL_CHUNK = 25  # measures between saved backfill progress
_YEAR = re.compile(r"^\d{4}$")
_KEY = re.compile(r"^(\d{4})/([A-Z]+)(\d+)$")

Bill = tuple[int, str, int]  # (2026, 'HB', 9)


def bill_key(bill: Bill) -> str:
    return f"{bill[0]}/{bill[1]}{bill[2]}"


def parse_key(key: str) -> Bill:
    m = _KEY.match(key)
    if not m:
        raise ValueError(f"not a measure key: {key!r}")
    return int(m[1]), m[2], int(m[3])


def row_digest(row: ListRow) -> str:
    text = "\x1f".join((row.title, row.actions))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


@dataclass
class State:
    """The cursor (ingest.cursors), as one object."""

    # year -> measure ('HB9') -> [digest of its list row, local day the row last changed ('' when
    # only a backfill has seen it)]
    lists: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    tables: dict[str, str] = field(default_factory=dict)  # year -> grid digest last stored
    folders: dict[str, str] = field(default_factory=dict)  # 'year/folder' -> listing digest
    files: dict[str, dict[str, str]] = field(default_factory=dict)  # 'year/folder' -> name -> stamp
    numbered: dict[str, str] = field(default_factory=dict)  # 'year/010.084.PDF' -> bill key or ''
    fetched: dict[str, str] = field(default_factory=dict)  # bill key -> last read (UTC ISO)
    pages: dict[str, str] = field(default_factory=dict)  # bill key -> digest last committed
    listed_on: dict[str, str] = field(default_factory=dict)  # year -> local day its list was read
    retry: dict[str, int] = field(default_factory=dict)  # bill key -> failed runs
    # Measures whose backfill chunk failed: retried as a backfill, so their history stays silent.
    quiet: dict[str, int] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None  # {'bills': [keys], 'done': n}
    rotated_on: str | None = None  # local day of the last out-of-session rotation (K-419)
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            lists={
                y: {n: list(v) for n, v in rows.items()}
                for y, rows in (value.get("lists") or {}).items()
            },
            tables=dict(value.get("tables") or {}),
            folders=dict(value.get("folders") or {}),
            files={k: dict(v) for k, v in (value.get("files") or {}).items()},
            numbered=dict(value.get("numbered") or {}),
            fetched=dict(value.get("fetched") or {}),
            pages=dict(value.get("pages") or {}),
            listed_on=dict(value.get("listed_on") or {}),
            retry={k: int(v) for k, v in (value.get("retry") or {}).items()},
            quiet={k: int(v) for k, v in (value.get("quiet") or {}).items()},
            backfill=value.get("backfill"),
            rotated_on=value.get("rotated_on"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "lists": self.lists,
                "tables": self.tables,
                "folders": self.folders,
                "files": self.files,
                "numbered": self.numbered,
                "fetched": self.fetched,
                "pages": self.pages,
                "listed_on": self.listed_on,
                "retry": self.retry,
                "quiet": self.quiet,
                "backfill": self.backfill,
                "rotated_on": self.rotated_on,
                "checked_at": self.checked_at,
            }
        )

    def keep_years(self, years: Iterable[int]) -> None:
        """Forget the sessions no longer tracked."""
        kept = {str(y) for y in years}
        self.lists = {y: v for y, v in self.lists.items() if y in kept}
        self.tables = {y: v for y, v in self.tables.items() if y in kept}
        self.listed_on = {y: v for y, v in self.listed_on.items() if y in kept}
        for queue in (
            self.folders,
            self.files,
            self.numbered,
            self.fetched,
            self.pages,
            self.retry,
            self.quiet,
        ):
            for key in [k for k in queue if k.split("/")[0] not in kept]:
                del queue[key]

    def vote_files(self, bill: Bill) -> list[str]:
        """The roll call files filed for a measure: by its name, or by number and read."""
        year, bill_type, number = bill
        key = bill_key(bill)
        names = self.files.get(f"{year}/{endpoints.VOTES}", {})
        return sorted(
            n
            for n in names
            if file_bill(n) == (bill_type, number) or self.numbered.get(f"{year}/{n}") == key
        )

    def digest(self, bill: Bill, page: str) -> str:
        """The page's digest with the folder stamps of its roll calls."""
        names = self.files.get(f"{bill[0]}/{endpoints.VOTES}", {})
        stamps = "\x1f".join(f"{n}={names[n]}" for n in self.vote_files(bill))
        return _sha(f"{page}\x1e{stamps}".encode())


def tracked_years(conn: Any, today: date) -> list[int]:
    """New Mexico's core.sessions rows named by a year, from this year or last year."""
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where jurisdiction_id = %s", (NM,))
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return sorted(int(s) for s in rows if _YEAR.match(s) and int(s) >= today.year - 1)


def open_years(conn: Any, today: date) -> set[int]:
    """The tracked years whose dated core.sessions row covers today."""
    cur = conn.cursor()
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s"
        " and start_date <= %s and (end_date is null or end_date >= %s)",
        (NM, today, today),
    )
    rows = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return {int(s) for s in rows if _YEAR.match(s)}


def _get(client: Any, name: str, url: str, headers: dict[str, str] | None = None) -> RawPart:
    resp = client.get(url, headers=headers) if headers else client.get(url)
    if resp.status != 200:
        raise FetchFailed(f"{url}: HTTP {resp.status}")
    return fast.part_of(name, resp)


class BillAdapter:
    """Parses one measure's page and roll calls per ref, for `run_refs`."""

    name = SOURCE
    jurisdictions = [NM]

    def __init__(self, held: dict[str, tuple[RawObject, str]]) -> None:
        self.held = held
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    @staticmethod
    def ref(bill: Bill) -> RawRef:
        year, bill_type, number = bill
        return RawRef(SOURCE, bill_key(bill), {"year": year, "type": bill_type, "number": number})

    def fetch(self, ref: RawRef) -> RawObject:
        return self.held[ref.key][0]

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        p = raw.ref.params
        votes = [(part.name[5:], part.body) for part in raw.parts if part.name.startswith("vote-")]
        return [
            parse_bill(
                raw.part("bill").body, int(p["year"]), str(p["type"]), int(p["number"]), votes
            )
        ]


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, NM, today)


@dataclass
class _Run(RunContext):
    """The shared run context with New Mexico's cursor."""

    state: State = field(default_factory=State)
    years: list[int] = field(default_factory=list)
    open: set[int] = field(default_factory=set)
    rotate: int = ROTATE_IN_SESSION
    pdfs: dict[str, RawPart] = field(default_factory=dict)  # 'year/name' -> this run's fetch
    _form: tuple[dict[str, str], dict[str, str], dict[str, str]] | None = None

    def vote_part(self, year: int, name: str) -> RawPart:
        key = f"{year}/{name}"
        if key not in self.pdfs:
            self.pdfs[key] = _get(self.client, f"vote-{name}", endpoints.vote(year, name))
        return self.pdfs[key]

    def read(self, bill: Bill) -> tuple[RawObject, str] | None:
        """The measure's page and digest; None when the digest is the one last committed.
        Otherwise its roll calls are fetched too."""
        year, bill_type, number = bill
        ref = BillAdapter.ref(bill)
        page = _get(self.client, "bill", endpoints.bill(year, bill_type, number))
        digest = self.state.digest(bill, page_digest(page.body))
        if self.state.pages.get(ref.key) == digest:
            return None
        votes = tuple(self.vote_part(year, n) for n in self.state.vote_files(bill))
        return RawObject(ref, (page, *votes)), digest

    def commit(self, kind: RunKind, bills: Iterable[Bill]) -> set[Bill]:
        """Fetch, store, parse and commit these measures. Returns the ones that failed. A page
        whose digest is the one last committed is not stored, parsed or committed (rule 4). A
        page of an unknown shape stops the run."""
        wanted = sorted(set(bills))
        if not wanted:
            return set()
        held: dict[str, tuple[RawObject, str]] = {}
        adapter = BillAdapter(held)
        lost: list[dict[str, str]] = []

        def changed() -> Iterable[RawRef]:
            """Each measure, fetched one at a time: only a changed one goes on."""
            for bill in wanted:
                key = bill_key(bill)
                try:
                    got = self.read(bill)
                except ShapeChanged:
                    raise
                except Exception as e:  # one bad fetch must not stop the run
                    lost.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                    continue
                if got is None:
                    self.counts["pages_unchanged"] += 1
                    continue
                held[key] = got
                yield got[0].ref

        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, changed(), timezone=TZ)
        for k, v in result.counts.items():
            if k != "skipped":
                self.counts[k] += v
        shape = [e for e in result.errors if e["error"].startswith(ShapeChanged.__name__)]
        if shape:
            raise ShapeChanged(f"{shape[0]['ref']}: {shape[0]['error']}")
        errors = lost + result.errors
        self.errors.extend(errors)
        failed = {parse_key(e["ref"]) for e in errors}
        stamp = self.now.isoformat()
        for bill in wanted:
            key = bill_key(bill)
            if bill in failed:
                continue
            self.state.fetched[key] = stamp
            if key in held:
                self.state.pages[key] = held[key][1]
        return failed

    # --- the change list ---------------------------------------------------------------------

    def form(self) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """The search form's hidden fields and sessions, and the run's cookie: read once."""
        if self._form is None:
            cookie = endpoints.antixsrf_cookie()
            part = _get(self.client, "form", endpoints.LIST, cookie)
            hidden, sessions = form_fields(part.body)
            self._form = (hidden, sessions, cookie)
        return self._form

    def read_year(self, year: int, *, everything: bool) -> set[Bill]:
        """Read a year's listing and return the measures whose row changed (all of them when
        `everything`). An unchanged result table stores and returns nothing."""
        hidden, sessions, cookie = self.form()
        name = endpoints.session_name(year)
        if name not in sessions:
            self.counts["session_not_listed"] += 1
            return set()
        resp = self.client.post(
            endpoints.LIST,
            endpoints.list_form(hidden, sessions[name]),
            endpoints.FORM_TYPE,
            headers=cookie,
        )
        if resp.status != 200:
            raise FetchFailed(f"{endpoints.LIST} ({name}): HTTP {resp.status}")
        part = fast.part_of(f"list-{year}", resp)
        digest = _sha(grid_bytes(part.body))
        if not everything and self.state.tables.get(str(year)) == digest:
            self.counts["list_unchanged"] += 1
            return set()
        day = self.today.isoformat()
        self.sink(RawObject(RawRef(SOURCE, f"{year}/list/{day}"), (part,)))  # raw first
        rows = parse_list(part.body, name)
        held = self.state.lists.setdefault(str(year), {})
        changed: set[Bill] = set()
        for row in rows:
            digest_row = row_digest(row)
            short = f"{row.bill_type}{row.number}"
            old = held.get(short)
            if everything or old is None or old[0] != digest_row:
                changed.add((year, row.bill_type, row.number))
                # A backfill marks no change day: its rows are not news for the rotation.
                held[short] = [digest_row, "" if everything else day]
        self.state.tables[str(year)] = digest
        self.counts["listed"] += len(rows)
        self.counts["list_changed"] += 0 if everything else len(changed)
        return changed

    def read_folders(self, year: int) -> set[Bill]:
        """Read a year's folder listings and return the listed measures a new or changed file
        names. A roll call filed by number is read to learn its measure."""
        listed = self.state.lists.get(str(year), {})
        woken: set[Bill] = set()
        for folder in endpoints.FOLDERS:
            where = f"{year}/{folder}"
            try:
                part = _get(self.client, f"folder-{folder}", endpoints.folder(year, folder))
            except FetchFailed as e:  # a folder not made yet, or a bad answer: next run
                self.errors.append({"ref": where, "error": f"FetchFailed: {e}"})
                continue
            digest = _sha(part.body)
            if self.state.folders.get(where) == digest:
                self.counts["folder_unchanged"] += 1
                continue
            self.sink(RawObject(RawRef(SOURCE, f"{where}/{self.today.isoformat()}"), (part,)))
            entries = parse_folder(part.body)
            old = self.state.files.get(where, {})
            new = {e.name: e.stamp for e in entries}
            complete = True
            for name, stamp in new.items():
                if old.get(name) == stamp and (
                    folder != endpoints.VOTES
                    or file_bill(name) is not None
                    or f"{year}/{name}" in self.state.numbered
                ):
                    continue
                owner = file_bill(name)
                if owner is None and folder == endpoints.VOTES:
                    try:
                        rc = parse_roll_call(self.vote_part(year, name).body)
                    except Exception as e:
                        self.errors.append(
                            {"ref": f"{where}/{name}", "error": f"{type(e).__name__}: {e}"}
                        )
                        complete = False
                        continue
                    self.sink(
                        RawObject(
                            RawRef(SOURCE, f"{year}/vote/{name}"), (self.vote_part(year, name),)
                        )
                    )
                    owner = rc.measure
                    self.state.numbered[f"{year}/{name}"] = (
                        bill_key((year, *owner)) if owner else ""
                    )
                    self.counts["numbered_read"] += 1
                if owner is not None and f"{owner[0]}{owner[1]}" in listed:
                    woken.add((year, owner[0], owner[1]))
            self.state.files[where] = new
            if complete:
                self.state.folders[where] = digest
        self.counts["folder_changed"] += len(woken)
        return woken

    # --- the runs ----------------------------------------------------------------------------

    def rotation(self, skip: set[Bill]) -> list[Bill]:
        """The measures to re-read: recently changed first, then those of a session open today,
        then the rest, the longest unread first in each group."""
        recent = (self.today - LOOKBACK).isoformat()
        candidates = []
        for year in self.years:
            for short, (_, changed_on) in self.state.lists.get(str(year), {}).items():
                m = re.match(r"^([A-Z]+)(\d+)$", short)
                assert m is not None
                bill = (year, m[1], int(m[2]))
                if bill in skip:
                    continue
                read = self.state.fetched.get(bill_key(bill), "")
                candidates.append((changed_on < recent, year not in self.open, read, bill))
        return [c[-1] for c in sorted(candidates)[: self.rotate]]

    def due(self, queue: dict[str, int], skip: set[Bill]) -> set[Bill]:
        """At most RETRY_PER_RUN of a failed queue, fewest attempts first, then by key."""
        keys = sorted((n, k) for k, n in queue.items() if parse_key(k) not in skip)
        self.counts["retries_waiting"] += max(0, len(keys) - RETRY_PER_RUN)
        return {parse_key(k) for _, k in keys[:RETRY_PER_RUN]}

    def list_due(self, year: int) -> bool:
        """In session, a year whose session is not open today has its list read once a day."""
        if not self.session or year in self.open:
            return True
        return self.state.listed_on.get(str(year)) != self.today.isoformat()

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            bills: set[Bill] = set()
            for year in self.years:
                bills |= self.read_year(year, everything=True)
                self.read_folders(year)
                state.listed_on[str(year)] = self.today.isoformat()
            state.backfill = {"bills": [bill_key(b) for b in sorted(bills)], "done": 0}
            save_cursor(self.conn, SOURCE, NM, state.cursor())
        todo = [parse_key(k) for k in state.backfill["bills"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for bill in self.commit("backfill", chunk):
                state.quiet[bill_key(bill)] = 1
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, NM, state.cursor())
        state.backfill = None

    def live(self) -> None:
        state = self.state
        wanted: set[Bill] = set()
        for year in self.years:
            if not self.list_due(year):
                self.counts["list_not_due"] += 1
                continue
            # A year first tracked after the backfill is read in full, so its new bills alert.
            wanted |= self.read_year(year, everything=False)
            wanted |= self.read_folders(year)
            state.listed_on[str(year)] = self.today.isoformat()
        retry = self.due(state.retry, wanted)
        quiet = self.due(state.quiet, wanted | {parse_key(k) for k in state.retry})
        rotated = set(self.rotation(wanted | retry | quiet))
        self.counts["bills"] = len(wanted | retry | quiet)
        self.counts["rotated"] = len(rotated)
        failed = self.commit("live", wanted | retry | rotated)
        failed_quiet = self.commit("backfill", quiet)
        for queue, done, bad in (
            (state.retry, wanted | retry | rotated, failed),
            (state.quiet, quiet, failed_quiet),
        ):
            for bill in done - bad:
                queue.pop(bill_key(bill), None)
            for bill in bad:
                key = bill_key(bill)
                queue[key] = queue.get(key, 0) + 1
                if queue[key] >= RETRY_LIMIT:
                    queue.pop(key)
                    self.errors.append({"ref": key, "error": f"gave up after {RETRY_LIMIT} runs"})
        for bill in wanted:  # a live read of a quiet measure settles it
            state.quiet.pop(bill_key(bill), None)
        self.counts["retry"] = len(state.retry) + len(state.quiet)


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    rotate: int | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, within the idle pace).
    `rotate` sets how many measures are re-read whatever the list says (default: by session,
    and out of session only on the first live run of a Mountain day)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, NM).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("nm-nmlegis"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    years = tracked_years(conn, today)
    opened = open_years(conn, today) & set(years)
    state.keep_years(years)
    daily = False
    if rotate is None:
        if session:
            rotate = ROTATE_IN_SESSION
        elif state.rotated_on != today.isoformat():
            rotate, daily = ROTATE_OUT_OF_SESSION, kind == "live"
        else:
            rotate = 0  # out of session the rotation is daily; this start is the check only

    def make_context(
        conn: Any,
        client: CountingClient,
        store: RawStore,
        run_id: int,
        kind: RunKind,
        now: datetime,
        today: date,
        session: bool,
    ) -> _Run:
        return _Run(
            conn,
            client,
            store,
            run_id,
            kind,
            now,
            today,
            session,
            state=state,
            years=years,
            open=opened,
            rotate=rotate,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
            if daily:
                state.rotated_on = today.isoformat()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, NM, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=NM,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def run_all(conn: Any, client: Any, store: RawStore) -> RunResult | None:
    """The bill run, then the hearing step at the same pace. A hearing failure is reported
    without disturbing the bills that already committed (decision 0565)."""
    first = not bool(load_cursor(conn, SOURCE, NM).value)
    result = run_live(conn, client, store)
    if result is not None:
        try:
            hearings.run_live(conn, client, store, live=not first)
        except Exception as e:  # noqa: BLE001 - the bill run is already committed
            print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
    return result


# K-762 (decision 0726): no poll probe. The vote and final PDF folders a probe could watch would
# miss ordinary action changes; the action list is the 1.8 MB POST the run already makes. Its
# 15-minute cron line stays.
def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.nm_nmlegis.live",
        run=run_all,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
