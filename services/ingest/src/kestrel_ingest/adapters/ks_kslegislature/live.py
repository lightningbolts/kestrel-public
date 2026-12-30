"""The Kansas fast adapter's live runner (K-123, decision 0166; decisions 0149 and 0150).

    python -m kestrel_ingest.adapters.ks_kslegislature.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab, off until the owner turns it
on). It reads the Kansas Legislature's keyless REST API (`parse`), one request every `PACE`
seconds (the anonymous limit is 30 a minute). Each start does one of:

* **Backfill.** With no cursor: note the newest action and roll call first (so nothing entered
  during the backfill is lost), then every `bill_status/` page of the biennium (8 pages of 200
  bills), then every roll call (`votes/` pages and each `votes/<apn>/`). A backfill run writes no
  events (rule 5), and saves its place after each page, so a stopped backfill resumes.
* **Live run**, on every start while a dated `core.sessions` row of Kansas covers today, else
  once a day (`fast.is_due`):
  1. `events/` (newest first): the actions entered since the cursor's mark name the bills to
     read. One page of 100 is one request; more pages only when all of it is new.
  2. Each named bill's `bill_status/<BILLNO>/`, or the 8 list pages when more than `BULK`
     bills changed. Every bill goes through the shared committer (`pipeline.runner.run_refs`):
     an unchanged bill writes nothing.
  3. `votes/` ordered by revision (newest first): each new or revised roll call's
     `votes/<apn>/`, written with `commit_bill_votes`. A new roll call records vote.recorded.
  4. Once a day, a sweep of every list page (8 requests) as a backstop for an edited entry the
     change list does not show.

An unchanged bill costs no database round trip (K-264, decision 0343). The run reads the stored
`content_hash` of every Kansas bill of the biennium in one query, and a bill held from a list page
whose snapshot hashes the same is skipped before `run_refs`: no raw object, no statements. The
sweep also keeps each list page's SHA-256 in the cursor (`pages`): a page byte for byte the one
the last sweep wrote in full is not stored again and not parsed. Linking an unchanged bill's casts,
sponsors and committees to people and committees added later is left to the people and committee
imports (`legislators.relink_chambers`, `committees`), which relink whenever they add one.

The API sends no ETag or Last-Modified, so a list whose body is byte for byte the last one is
treated as a 304: not stored again and not parsed. Every other payload is stored with an
`ingest.raw_objects` row before it is parsed (rule 3).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ks_kslegislature import hearings, parse
from kestrel_ingest.adapters.ks_kslegislature.parse import KS, SOURCE, TZ, Entry, ShapeError
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, counts_match
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.pipeline.stored_hashes import read_stored
from kestrel_ingest.snapshot import BillSnapshot

BULK = 16  # more changed bills than this are read from the 8 list pages instead
OVERLAP = timedelta(minutes=10)  # entries this far behind the mark are compared by digest
MAX_PAGES = 10  # change list pages per run; past this the run sweeps every bill
MAX_ATTEMPTS = 6  # runs a failed bill or roll call is retried before it is dropped


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def ensure_ks(conn: Any, biennium: str) -> None:
    """Kansas, its chambers, and the biennium's session under the identifier Open States uses
    ('2025-2026'), so both sources write one bill. Dates come from Open States (or by hand); a
    session this runner adds has none, so it runs once a day until they are set."""
    ensure_state(conn, "ks")
    ident = parse.session_identifier(biennium)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (KS, ident, f"{ident} Regular Session"),
    )
    conn.commit()


# --- the change lists ----------------------------------------------------------------------------


@dataclass
class Mark:
    """How far a change list has been read: the newest stamp, and the digest of every entry
    within OVERLAP of it (so an entry with the same stamp, or entered a little late, is still
    new). `sha` is the last page body read, which the API cannot answer 304 to."""

    stamp: str | None = None
    edge: dict[str, str] = field(default_factory=dict)  # digest -> stamp
    sha: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any] | None) -> Mark:
        value = value or {}
        return cls(value.get("stamp"), dict(value.get("edge") or {}), value.get("sha"))

    def dump(self) -> dict[str, Any]:
        return {"stamp": self.stamp, "edge": self.edge, "sha": self.sha}

    def floor(self) -> str | None:
        if self.stamp is None:
            return None
        return (datetime.fromisoformat(self.stamp) - OVERLAP).isoformat()

    def is_new(self, e: Entry) -> bool:
        floor = self.floor()
        return floor is None or (e.stamp >= floor and e.digest not in self.edge)

    def advance(self, entries: Iterable[Entry]) -> None:
        entries = list(entries)
        stamps = [e.stamp for e in entries] + ([self.stamp] if self.stamp else [])
        if not stamps:
            return
        self.stamp = max(stamps)
        floor = self.floor() or ""
        edge = {**self.edge, **{e.digest: e.stamp for e in entries}}
        self.edge = {d: s for d, s in edge.items() if s >= floor}


@dataclass
class Found:
    entries: list[Entry]  # every entry read, new or not
    new: list[Entry]
    complete: bool  # the pages reached back past the mark (or the list's end)
    pages: int
    unchanged: bool = False  # the first page was the last one read


def read_list(
    ctx: RunContext,
    mark: Mark,
    url_of: Callable[[int], str],
    page_size: int,
    parse_page: Callable[[bytes], parse.Page],
    name: str,
    max_pages: int = MAX_PAGES,
) -> Found:
    """Read a newest-first change list until a page reaches back past the mark."""
    entries: list[Entry] = []
    offset = pages = 0
    floor = mark.floor()
    while pages < max_pages:
        part = fast.get_part(ctx.client, name, url_of(offset))
        sha = hashlib.sha256(part.body).hexdigest()
        if pages == 0 and sha == mark.sha:
            ctx.counts[f"{name}_unchanged"] += 1
            return Found([], [], True, 1, unchanged=True)
        ctx.sink(RawObject(RawRef(SOURCE, f"{name}/{offset}", {}), (part,)))  # raw first
        page = parse_page(part.body)
        if pages == 0:
            mark.sha = sha
        entries.extend(page.entries)
        pages += 1
        offset += page_size
        oldest = min((e.stamp for e in page.entries), default=None)
        if not page.more or oldest is None or (floor is not None and oldest < floor):
            return Found(entries, [e for e in entries if mark.is_new(e)], True, pages)
    return Found(entries, [e for e in entries if mark.is_new(e)], floor is None, pages)


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('ks-kslegislature', Kansas), as JSON:

    * `biennium`: 'b2025_26'.
    * `events` and `votes`: each change list's `Mark`.
    * `retry`: per bill number, failed runs and whether it failed in the backfill.
    * `vote_retry`: per roll call apn, failed runs, its bill, and whether it was a backfill.
    * `backfill`: the backfill's place ({'bills': offset, 'votes': offset}) until it finishes.
    * `checked_at` (last finished run) and `swept_on` (last daily sweep).
    * `pages`: per list page offset, the SHA-256 of the body the last sweep read and wrote in
      full, and `last_page`, the offset of the last page that sweep read. The API sends no ETag,
      so this stands in for a conditional GET (K-264).
    """

    biennium: str = ""
    events: Mark = field(default_factory=Mark)
    votes: Mark = field(default_factory=Mark)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    vote_retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    swept_on: str | None = None
    pages: dict[str, str] = field(default_factory=dict)
    last_page: int | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            biennium=str(value.get("biennium", "")),
            events=Mark.load(value.get("events")),
            votes=Mark.load(value.get("votes")),
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            vote_retry={str(k): dict(v) for k, v in (value.get("vote_retry") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            swept_on=value.get("swept_on"),
            pages={str(k): str(v) for k, v in (value.get("pages") or {}).items()},
            last_page=value.get("last_page"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "biennium": self.biennium,
            "events": self.events.dump(),
            "votes": self.votes.dump(),
            "retry": self.retry,
            "vote_retry": self.vote_retry,
            "checked_at": self.checked_at,
            "swept_on": self.swept_on,
            "pages": self.pages,
            "last_page": self.last_page,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


# --- the adapter (for run_refs) ------------------------------------------------------------------


class KansasAdapter:
    """Bills by number. A bill read from a list page is served from `pages` (the page itself is
    stored raw first); any other is fetched from its detail URL."""

    name = SOURCE
    jurisdictions = [KS]

    def __init__(self, client: Fetcher, biennium: str) -> None:
        self.client = client
        self.biennium = biennium
        self.pages: dict[str, tuple[str, bytes]] = {}  # bill number -> (page URL, its JSON)
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, billno: str) -> RawRef:
        return RawRef(SOURCE, f"{self.biennium}/{billno}", {"billno": billno})

    def fetch(self, ref: RawRef) -> RawObject:
        billno = str(ref.params["billno"])
        held = self.pages.get(billno)
        if held is not None:
            url, body = held
            part = RawPart("legislation", url, datetime.now(UTC), 200, "application/json", body)
        else:
            part = fast.get_part(self.client, "legislation", parse.bill_url(self.biennium, billno))
        return RawObject(ref, (part,))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        body = raw.part("legislation").body
        # A detail answer wraps the bill in `results`; a bill taken from a page is the row.
        doc = parse._json(body)
        row = parse.parse_bill_detail(body) if isinstance(doc, dict) and "results" in doc else doc
        snap = parse.bill_snapshot(row, self.biennium)
        if f"{self.biennium}/{row['BILLNO']}" != raw.ref.key:
            raise ShapeError(f"{raw.ref.key}: the source answered {row['BILLNO']}")
        return [snap]


# --- the run -------------------------------------------------------------------------------------


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)
    keep: Callable[[str], bool] = lambda billno: True
    people: dict[str, str] = field(default_factory=dict)
    hashes: dict[str, bytes] = field(default_factory=dict)  # source_key -> stored content_hash
    asked: set[str] = field(default_factory=set)  # the keys `hashes` was read for, once a run

    def adapter(self) -> KansasAdapter:
        return KansasAdapter(self.client, self.state.biennium)

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, KS, self.state.cursor())

    def commit_bills(
        self, adapter: KansasAdapter, kind: RunKind, numbers: Iterable[str]
    ) -> set[str]:
        """Fetch (or take from a read page), store, parse, and commit these bills. Returns the
        numbers that failed."""
        numbers = sorted({n for n in numbers if self.keep(n)}, key=parse.split_billno)
        local = {n: self.local_hash(adapter, n) for n in numbers}
        b = self.state.biennium
        pairs = [(f"{b}/{n}", h) for n, h in local.items()]
        read_stored(self.conn, SOURCE, f"{b}/%", pairs, self.hashes, self.asked)
        numbers = [n for n in numbers if not self.unchanged(n, local[n])]
        if not numbers:
            return set()
        refs = [adapter.ref(n) for n in numbers]
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update(result.counts)
        self.errors.extend(result.errors)
        return {e["ref"].split("/")[-1] for e in result.errors}

    def local_hash(self, adapter: KansasAdapter, billno: str) -> bytes | None:
        """The content_hash of a bill held from a list page; None when it is not held or does
        not parse."""
        held = adapter.pages.get(billno)
        if held is None:
            return None
        try:
            snap = parse.bill_snapshot(parse._json(held[1]), self.state.biennium)
            return content_hash(normalize(snap))
        except Exception:
            return None

    def unchanged(self, billno: str, local: bytes | None) -> bool:
        """True when a bill held from a list page hashes (`local`) the same as the stored one,
        so the committer would write nothing (rule 4). Its list page is already stored raw (rule
        3). Any doubt (not held, not stored, a parse error) sends the bill to the committer.
        The stored hashes of the run's bills are read by `commit_bills` (K-1050)."""
        if local is None:
            return False
        stored = self.hashes.get(f"{self.state.biennium}/{billno}")
        if stored is None:
            return False
        same = local == stored
        if same:
            self.counts["unchanged"] += 1
            self.counts["hash_skipped"] += 1
        return same

    def read_page(
        self, adapter: KansasAdapter, offset: int, skip_same: bool = False
    ) -> tuple[list[str] | None, bool, str]:
        """One bill_status list page, stored raw; its bills are held for `adapter.fetch`. With
        `skip_same`, a body byte for byte the one the last sweep wrote in full is neither stored
        nor parsed: it returns no numbers, and `more` is true unless the page was the last one
        that sweep read (an added bill changes every page, since each states the count). Also
        returns the body's SHA-256."""
        url = parse.bills_url(self.state.biennium, offset)
        part = fast.get_part(self.client, "bill_status", url)
        sha = hashlib.sha256(part.body).hexdigest()
        self.counts["bill_pages"] += 1
        if skip_same and self.state.pages.get(str(offset)) == sha:
            self.counts["bill_pages_unchanged"] += 1
            last = self.state.last_page
            return None, last is not None and offset < last, sha
        self.sink(RawObject(RawRef(SOURCE, f"{self.state.biennium}/bills/{offset}", {}), (part,)))
        rows, _, more = parse.parse_bill_page(part.body)
        numbers = []
        for row in rows:
            billno = str(row["BILLNO"])
            parse.split_billno(billno)
            adapter.pages[billno] = (url, parse.canonical(row))
            numbers.append(billno)
        return numbers, more, sha

    def sweep(self, adapter: KansasAdapter, kind: RunKind, only: set[str] | None) -> set[str]:
        """Every list page; commits each page's bills (or only those in `only`) as it goes.

        The daily sweep (`only` None) skips a page whose body is the one the last sweep wrote in
        full, and keeps each fully written page's digest. A sweep for named bills reads every
        page, because the change list says something on it changed."""
        failed: set[str] = set()
        offset, more = 0, True
        pages: dict[str, str] = {}
        while more:
            numbers, more, sha = self.read_page(adapter, offset, skip_same=only is None)
            if numbers is None:
                pages[str(offset)] = sha
            else:
                bad = self.commit_bills(
                    adapter, kind, numbers if only is None else [n for n in numbers if n in only]
                )
                failed |= bad
                if only is None and not bad:
                    pages[str(offset)] = sha
            offset += parse.BILLS_PAGE
        if only is None:
            self.state.pages = pages
            self.state.last_page = offset - parse.BILLS_PAGE
        return failed

    # --- roll calls ------------------------------------------------------------------------

    def load_people(self) -> None:
        """Kansas legislators by member id, from the kslegislature.gov links Open States lists."""
        cur = self.conn.cursor()
        cur.execute(
            "select distinct p.id::text, l ->> 'url' from core.people p"
            " cross join lateral jsonb_array_elements(p.links) l"
            " join core.person_roles r on r.person_id = p.id"
            " where r.chamber_id in ('ks-upper', 'ks-lower') and l ->> 'url' ilike %s",
            ("%kslegislature%/members/%",),
        )
        found: dict[str, set[str]] = {}
        for pid, url in cur.fetchall():
            kpid = parse.member_kpid(url)
            if kpid:
                found.setdefault(kpid, set()).add(pid)
        self.conn.commit()
        self.people = {k: next(iter(v)) for k, v in found.items() if len(v) == 1}

    def vote(self, apn: str, kind: RunKind) -> str | None:
        """Fetch, store, and write one roll call. Returns the bill number when the bill is not in
        core yet (nothing written), else None."""
        biennium = self.state.biennium
        part = fast.get_part(self.client, "vote", parse.vote_url(biennium, apn))
        ids = self.sink(RawObject(RawRef(SOURCE, f"{biennium}/vote/{apn}", {}), (part,)))
        billno, snap = parse.vote_snap(part.body, self.people)
        bill_type, number = parse.split_billno(billno)
        if counts_match(snap) is False:
            self.counts["counts_mismatch"] += 1
        self.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            self.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=KS,
            session_identifier=parse.session_identifier(biennium),
            bill_type=bill_type,
            base_number=number,
            run_id=self.run_id,
            run_kind=kind,
            raw_object_id=ids.get("vote"),
        )
        if done is None:
            return billno
        self.counts["votes_written"] += done.written
        self.counts["events"] += done.recorded
        return None

    def votes(self, wanted: dict[str, tuple[str, bool]]) -> None:
        """Write these roll calls (apn -> (bill, backfill?)). One whose bill is missing reads the
        bill first; a failure goes to `vote_retry`."""
        adapter = self.adapter()
        for apn, (billno, quiet) in sorted(wanted.items()):
            if not self.keep(billno):
                continue
            kind: RunKind = "backfill" if quiet or self.kind == "backfill" else "live"
            try:
                missing = self.vote(apn, kind)
                if missing is not None:
                    self.commit_bills(adapter, kind, [missing])
                    if self.vote(apn, kind) is not None:
                        raise LookupError(f"{billno} is not in core")
                self.state.vote_retry.pop(apn, None)
            except Exception as e:
                self.conn.rollback()
                self.errors.append({"ref": apn, "error": f"{type(e).__name__}: {e}"})
                entry = self.state.vote_retry.get(apn, {"bill": billno, "backfill": quiet})
                attempts = int(entry.get("attempts", 0)) + 1
                if attempts >= MAX_ATTEMPTS:
                    self.state.vote_retry.pop(apn, None)
                    self.errors.append({"ref": apn, "error": f"gave up after {attempts} runs"})
                else:
                    self.state.vote_retry[apn] = {**entry, "attempts": attempts}

    # --- backfill ----------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        biennium = state.biennium
        if state.backfill is None:
            # The marks first: anything entered while the backfill runs is read live later.
            for name, mark, url_of, size, page_of in self.lists():
                found = read_list(self, mark, url_of, size, page_of, name, max_pages=1)
                mark.advance(found.entries)
            state.backfill = {"bills": 0, "votes": 0}
            self.save()
        adapter = self.adapter()
        more = True
        while state.backfill.get("bills") is not None and more:
            offset = int(state.backfill["bills"])
            numbers, more, _ = self.read_page(adapter, offset)
            assert numbers is not None
            for n in self.commit_bills(adapter, "backfill", numbers):
                state.retry[n] = {"attempts": 1, "backfill": True}
            state.backfill["bills"] = None if not more else offset + parse.BILLS_PAGE
            self.save()
        state.backfill["bills"] = None
        while state.backfill.get("votes") is not None:
            offset = int(state.backfill["votes"])
            part = fast.get_part(self.client, "votes", parse.votes_url(biennium, offset))
            self.sink(RawObject(RawRef(SOURCE, f"votes/{offset}", {}), (part,)))
            page = parse.parse_votes(part.body)
            self.votes({e.key: (e.bills[0], True) for e in page.entries if e.bills})
            state.backfill["votes"] = offset + parse.VOTES_PAGE if page.more else None
            self.save()
        state.backfill = None

    def lists(
        self,
    ) -> list[tuple[str, Mark, Callable[[int], str], int, Callable[[bytes], parse.Page]]]:
        b = self.state.biennium
        return [
            (
                "events",
                self.state.events,
                lambda o: parse.events_url(b, o),
                parse.EVENTS_PAGE,
                parse.parse_events,
            ),
            (
                "votes",
                self.state.votes,
                lambda o: parse.votes_url(b, o),
                parse.VOTES_PAGE,
                parse.parse_votes,
            ),
        ]

    # --- live --------------------------------------------------------------------------------

    def run_live(self) -> None:
        state = self.state
        (_, emark, eurl, esize, epage), (_, vmark, vurl, vsize, vpage) = self.lists()
        events = read_list(self, emark, eurl, esize, epage, "events")
        changed = {b for e in events.new for b in e.bills}
        self.counts["actions_new"] = len(events.new)
        self.counts["bills_named"] = len(changed)
        sweep_due = state.swept_on != self.today.isoformat() or not events.complete
        retry = set(state.retry) - changed
        silent = {n for n in retry if state.retry[n].get("backfill")}
        adapter = self.adapter()
        if sweep_due:
            failed = self.sweep(adapter, "live", None)
            state.swept_on = self.today.isoformat()
            self.counts["swept"] += 1
        elif len(changed | retry) > BULK:
            failed = self.sweep(adapter, "live", changed | (retry - silent))
        else:
            failed = self.commit_bills(adapter, "live", changed | (retry - silent))
        failed |= self.commit_bills(adapter, "backfill", silent - failed)
        for n in (changed | retry) - failed:
            state.retry.pop(n, None)
        for n in failed:
            entry = state.retry.get(n, {})
            attempts = int(entry.get("attempts", 0)) + 1
            if attempts >= MAX_ATTEMPTS:
                state.retry.pop(n, None)
                self.errors.append({"ref": n, "error": f"gave up after {attempts} runs"})
            else:
                state.retry[n] = {**entry, "attempts": attempts}
        if not events.unchanged:
            # A bill that failed keeps its entries new: the mark moves only past the rest.
            emark.advance(e for e in events.entries if not set(e.bills) & failed)

        votes = read_list(self, vmark, vurl, vsize, vpage, "votes")
        wanted = {e.key: (e.bills[0], False) for e in votes.new if e.bills}
        for apn, entry in state.vote_retry.items():
            wanted.setdefault(apn, (str(entry["bill"]), bool(entry.get("backfill"))))
        self.counts["votes_new"] = len(wanted)
        self.votes(wanted)
        if not votes.unchanged:
            vmark.advance(votes.entries)
        self.counts["retry"] = len(state.retry) + len(state.vote_retry)


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, KS, today)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    keep: Callable[[str], bool] | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today). `keep`
    limits which bills are written (the tests write a few of the 1,483)."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, KS).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ks-kslegislature"),
    ):
        return None
    biennium = parse.biennium_of(today)
    if not cursor:
        state.biennium = biennium
    elif state.backfill is None and state.biennium != biennium:
        # A new biennium: its bills are new, so it starts live with fresh marks.
        state = State(biennium=biennium, retry=state.retry, swept_on=state.swept_on)
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    ensure_ks(conn, state.biennium)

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
        run = _Run(conn, client, store, run_id, kind, now, today, session, state=state)
        if keep is not None:
            run.keep = keep
        return run

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        ctx.load_people()
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live()
        state.checked_at = now.isoformat()
        ctx.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=KS,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class EventsProbe:
    """The cheap check of poll mode (K-762, decision 0726): the first page of each change list
    the live run reads, the events list and then the votes list. A quiet source repeats their
    bodies; a roll call with no matching event is still seen by the votes page within one probe.
    The API sends no ETag or Last-Modified, so `SourceProbe` compares the SHA-256 of each body,
    as the run's own `Mark.sha` does. The biennium comes from the adapter's own helper (decision
    0678)."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = local_today(self._now())
        biennium = parse.biennium_of(today)
        return self.state.changed(client, [parse.events_url(biennium), parse.votes_url(biennium)])


def main(argv: list[str]) -> int:
    def run(conn: Any, client: Any, store: RawStore) -> RunResult | None:
        client.min_interval = max(client.min_interval, parse.PACE)  # 30 requests a minute
        first = not bool(load_cursor(conn, SOURCE, KS).value)
        result = run_live(conn, client, store)
        if result is not None:
            try:
                hearings.run_live(conn, client, store, live=not first)
            except Exception as e:  # noqa: BLE001 - the bill run is already committed
                print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
        return result

    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ks_kslegislature.live",
        run=run,
        probe=EventsProbe(),
        jurisdiction_id=KS,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
