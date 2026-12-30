"""Missouri member votes from the House and Senate journals (K-350, decision 0421).

    python -m kestrel_ingest.adapters.mo_legislature.journal votes [<year>]
    python -m kestrel_ingest.adapters.mo_legislature.journal votes <year> --backfill [--from-day N]

Missouri's roll calls reach Kestrel from Open States with counts only: neither the House bill
XML nor the Senate's bill pages name the members, and Open States does not read the journals.
The journals do name them (`journals.py`). This runner reads them and attaches each roll call's
casts to the vote already stored for it, without a second vote and without an alert:

1. **Journals.** The House journal of each legislative day (`jrn001.pdf`, `jrn002.pdf`, ... until
   the House serves its error page) and each Senate journal on the Senate's list for the year.
   Each PDF is fetched once and stored raw (`ingest.raw_objects.source` 'mo-legislature-journal',
   rule 3) before it is parsed; a PDF whose bytes are already stored is not stored again (rule 4),
   and its stored row is reused.
2. **Matching.** A roll call is attached only to a live vote of another source on the same bill,
   in the same chamber, on the journal's day, with the same ayes and nays, that has no casts
   yet: the vote Open States stored. One stored vote takes one roll call. A roll call with no
   such vote (no bill named, a committee-only count, a vote Open States has not loaded yet) is
   counted and left alone: the journal never adds a roll call of its own.
3. **Writing.** The matched roll calls go through `commit_bill_votes` under the journal's own
   source. `precedence.ROLL_CALL_SOURCE` names it for Missouri, so the journal's row takes over
   Open States' copy (same chamber, date, ayes and nays; the copy is retired and points at it,
   decision 0095), and Open States then skips that roll call on its next import. The row keeps
   the stored vote's motion, kind, direction, threshold and result, so only the casts and the
   journal's own counts are new. Names are linked to members by the shared matcher
   (`pipeline.cast_names`). A roll call whose names do not add up to its printed counts keeps
   the counts, gets no casts, and is marked `counts_match = false` (the vote-sum check).

`--backfill` reads every journal of the year as a `backfill` run (no events, no deliveries,
rule 5) and never reads or moves the live cursor; a second backfill writes nothing. Without it,
the daily run reads only journals newer than its cursor (`ingest.cursors`,
'mo-legislature-journal'): the House journals from the next day number, and the Senate journals
the list adds. A journal with a roll call still waiting for its Open States vote is read again on
later runs for `PENDING_DAYS` after its day. A first run with no cursor is a backfill (rule 5).
Neither path ever records an event: every attached roll call was announced by its first source.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from kestrel_ingest.adapters.mo_legislature import endpoints as ep
from kestrel_ingest.adapters.mo_legislature.endpoints import JOURNAL_SOURCE, LOWER, MO, TZ, UPPER
from kestrel_ingest.adapters.mo_legislature.journals import (
    RollCall,
    parse_journal,
    parse_senate_list,
)
from kestrel_ingest.adapters.mo_legislature.parse import BillRef, ShapeChanged
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.http import PoliteClient, live_user_agent
from kestrel_ingest.lease import LeasedConnection, OutOfTime
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, vote_identity
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import VoteSnap

# What reading one journal came to: "missing" (not posted: a 404 or the House's error page),
# "failed" (the fetch failed), "unreadable" (stored, but the parser failed: an error in the run),
# "waiting" (a roll call on a bill still has no stored vote), or "done".
Outcome = Literal["missing", "failed", "unreadable", "waiting", "done"]
PENDING_DAYS = 7  # how long a journal with an unmatched roll call is read again
MAX_HOUSE_DAYS = 200  # a stop for the House day numbers, far past any session's last day


# --- the stored votes a journal's roll calls may take ------------------------------------------


@dataclass
class Stored:
    vote_id: str
    source_key: str
    bill: BillRef
    session: str
    aye: int
    nay: int
    casts: int
    ours: bool
    motion: str
    motion_kind: str
    direction: int | None
    threshold: str
    result: str | None
    taken: bool = False


# Live votes of Missouri in one chamber on one day, with their bill and how many casts they hold.
_STORED = """
select v.id::text, v.source_key, b.bill_type, b.base_number, s.identifier, v.reported_counts,
       (select count(*) from core.vote_casts c where c.vote_id = v.id),
       coalesce(r.source = %s, false), v.motion, v.motion_kind, v.direction, v.threshold, v.result
  from core.votes v
  join core.bills b on b.id = v.bill_id
  join core.sessions s on s.id = v.session_id
  left join ingest.raw_objects r on r.id = v.raw_object_id
 where s.jurisdiction_id = %s and v.chamber_id = %s and v.voted_on = %s
   and v.removed_at is null and v.committee_id is null and v.record_kind = 'roll_call'
 order by v.id
"""


def stored_votes(conn: Any, chamber_id: str, day: date) -> list[Stored]:
    cur = conn.cursor()
    cur.execute(_STORED, (JOURNAL_SOURCE, MO, chamber_id, day))
    out: list[Stored] = []
    for row in cur.fetchall():
        counts = json.loads(row[5]) if isinstance(row[5], str) else row[5] or {}
        _, _, _, aye, nay = vote_identity(chamber_id, day, None, counts)
        out.append(
            Stored(
                str(row[0]),
                row[1],
                BillRef(row[2], int(row[3])),
                row[4],
                aye,
                nay,
                int(row[6]),
                bool(row[7]),
                row[8],
                row[9],
                row[10],
                row[11],
                row[12],
            )
        )
    conn.commit()
    return out


def _tally(rc: RollCall) -> tuple[int, int]:
    return rc.counts.get("aye", 0), rc.counts.get("nay", 0)


def match(roll_calls: list[RollCall], stored: list[Stored]) -> list[tuple[RollCall, Stored]]:
    """Each roll call with the stored vote it attaches to: this source's own row (a journal read
    again), else the first live vote of another source on its bill with its ayes and nays and
    no casts. One stored vote takes one roll call."""
    own = {s.source_key: s for s in stored if s.ours}
    out: list[tuple[RollCall, Stored]] = []
    for rc in roll_calls:
        if rc.bill is None:
            continue
        if rc.source_key in own:
            out.append((rc, own[rc.source_key]))
            continue
        for s in stored:
            if (
                not s.ours
                and not s.taken
                and s.casts == 0
                and s.bill == rc.bill
                and (s.aye, s.nay) == _tally(rc)
            ):
                s.taken = True
                out.append((rc, s))
                break
    return out


def vote_snap(rc: RollCall, s: Stored) -> VoteSnap:
    """The roll call as the journal prints it, under the stored vote's motion and kind."""
    return VoteSnap(
        source_key=rc.source_key,
        day_seq=rc.day_seq,
        chamber_id=rc.chamber_id,
        voted_on=rc.voted_on,
        motion=s.motion,
        motion_kind=s.motion_kind,  # type: ignore[arg-type]
        direction=s.direction,  # type: ignore[arg-type]
        threshold=s.threshold,  # type: ignore[arg-type]
        result=s.result,  # type: ignore[arg-type]
        reported_counts=rc.counts,
        casts=rc.casts,
        count_failed=rc.count_failed,
    )


# --- the cursor ---------------------------------------------------------------------------------


@dataclass
class State:
    """The live cursor ('mo-legislature-journal', Missouri), as JSON: the year read, the next
    House day number to try, the Senate journal paths read, and per journal URL still waiting
    for an Open States vote, the journal's day."""

    year: int = 0
    house_next: int = 1
    senate_read: list[str] = field(default_factory=list)
    pending: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            year=int(value.get("year") or 0),
            house_next=int(value.get("house_next") or 1),
            senate_read=list(value.get("senate_read") or []),
            pending={str(k): str(v) for k, v in (value.get("pending") or {}).items()},
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "year": self.year,
                "house_next": self.house_next,
                "senate_read": self.senate_read,
                "pending": self.pending,
            }
        )


# --- one run ------------------------------------------------------------------------------------


def _sha(body: bytes) -> bytes:
    return hashlib.sha256(body).digest()


@dataclass
class _Run(RunContext):
    year: int = 0
    state: State | None = None  # None: a backfill that keeps off the live cursor

    def save(self) -> None:
        if self.state is not None:
            save_cursor(self.conn, JOURNAL_SOURCE, MO, self.state.cursor())
            self.conn.commit()

    def _raw_id(self, part: RawPart, key: str) -> int:
        """The raw row of this payload: the stored one when these bytes were stored before
        (rule 4), else a new one (rule 3)."""
        cur = self.conn.cursor()
        cur.execute(
            "select id from ingest.raw_objects where source = %s and url = %s and sha256 = %s"
            " order by id desc limit 1",
            (JOURNAL_SOURCE, part.url, _sha(part.body)),
        )
        row = cur.fetchone()
        self.conn.commit()
        if row is not None:
            self.counts["journals_unchanged"] += 1
            return int(row[0])
        return self.sink(RawObject(RawRef(JOURNAL_SOURCE, key, {}), (part,)))["journal"]

    def fetch(self, url: str) -> RawPart | None:
        """The journal's PDF, or None when it is not posted (a 404, or the House's error page
        served with a 200)."""
        resp = self.client.get(url)
        if resp.status == 404 or (resp.status == 200 and not resp.body.startswith(b"%PDF")):
            return None
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        return fast.part_of("journal", resp)

    def read(self, url: str, chamber_id: str, key: str) -> Outcome:
        """Fetch, store and write one journal (`Outcome`)."""
        try:
            part = self.fetch(url)
        except Exception as e:
            self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
            return "failed"
        if part is None:
            self.counts["journals_not_posted"] += 1
            return "missing"
        raw_id = self._raw_id(part, key)
        try:
            day, roll_calls = parse_journal(part.body, chamber_id)
        except (ShapeChanged, ValueError) as e:
            # Stored raw (rule 3); the error stands in the run log, and a backfill reads the
            # journal again once the parser is fixed.
            self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
            return "unreadable"
        self.counts["journals_read"] += 1
        self.counts["roll_calls"] += len(roll_calls)
        matched = match(roll_calls, stored_votes(self.conn, chamber_id, day))
        on_bill = [rc for rc in roll_calls if rc.bill is not None]
        waiting = len(on_bill) - len(matched)
        self.counts["roll_calls_no_bill"] += len(roll_calls) - len(on_bill)
        self.counts["roll_calls_unmatched"] += waiting
        by_bill: dict[tuple[str, BillRef], list[VoteSnap]] = defaultdict(list)
        for rc, s in matched:
            if rc.count_failed:
                self.counts["roll_calls_count_failed"] += 1
                self.errors.append(
                    {"ref": rc.source_key, "error": "names do not add up to the printed counts"}
                )
            by_bill[(s.session, s.bill)].append(vote_snap(rc, s))
        for (session, bill), votes in by_bill.items():
            done = commit_bill_votes(
                self.conn,
                votes,
                source=JOURNAL_SOURCE,
                jurisdiction_id=MO,
                session_identifier=session,
                bill_type=bill.bill_type,
                base_number=bill.number,
                run_id=self.run_id,
                run_kind=self.kind,
                raw_object_id=raw_id,
            )
            if done is not None:
                self.counts["votes_written"] += done.written
                self.counts["events"] += done.recorded
        if waiting == 0 or self.today - day > timedelta(days=PENDING_DAYS):
            return "done"
        return "waiting"

    # --- the two chambers -----------------------------------------------------------------

    def house(self, start: int) -> int:
        """House journals from day `start` until one is not posted. Returns the next day to
        try."""
        day = start
        while day < MAX_HOUSE_DAYS:
            url = ep.house_journal_url(self.year, day)
            outcome = self.read(url, LOWER, f"{self.year}/H/{day:03d}")
            if outcome in ("missing", "failed"):
                break  # not posted yet, or the host failed: the next run starts here again
            if self.state is not None:
                if outcome == "waiting":
                    self.state.pending[url] = LOWER
                else:
                    self.state.pending.pop(url, None)
                self.state.house_next = day + 1
                self.save()
            day += 1
        return day

    def senate(self, skip: set[str]) -> None:
        url = ep.senate_journal_list_url(self.year)
        try:
            resp = self.client.get(url)
            if resp.status != 200:
                raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
            paths = parse_senate_list(resp.body)
        except Exception as e:
            self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
            return
        for path in paths:
            if path in skip:
                continue
            journal = f"{ep.SENATE_SITE}{path}"
            outcome = self.read(journal, UPPER, f"{self.year}/S/{path.rsplit('/', 1)[-1]}")
            if outcome in ("missing", "failed") or self.state is None:
                continue  # read again on the next run
            if outcome == "waiting":
                self.state.pending[journal] = UPPER
            else:
                self.state.senate_read.append(path)
                self.state.pending.pop(journal, None)
            self.save()

    def pending(self) -> None:
        """The House journals read before that still wait for a vote (the Senate's are read
        again from the list, since they never joined `senate_read`)."""
        assert self.state is not None
        for url, chamber_id in sorted(self.state.pending.items()):
            if chamber_id != LOWER:
                continue
            day = int(url.rsplit("jrn", 1)[-1].removesuffix(".pdf"))
            if self.read(url, LOWER, f"{self.year}/H/{day:03d}") in ("done", "unreadable"):
                self.state.pending.pop(url, None)
                self.save()


def _run(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    year: int,
    kind: RunKind,
    state: State | None,
    now: datetime,
    first_day: int = 1,
) -> RunResult:
    today = fast.local_today(now, TZ)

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
        return _Run(conn, client, store, run_id, kind, now, today, session, year=year, state=state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if state is None:
            ctx.house(first_day)
            ctx.senate(set())
            return
        ctx.pending()
        ctx.house(state.house_next)
        ctx.senate(set(state.senate_read))
        ctx.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=JOURNAL_SOURCE,
        jurisdiction_id=MO,
        kind=kind,
        now=now,
        today=today,
        session=False,
        work=work,
        make_context=make_context,
    )


def run_backfill(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    year: int,
    *,
    first_day: int = 1,
    now: datetime | None = None,
) -> RunResult:
    """Every journal of the year as a backfill run (rule 5): the House's from day `first_day`
    (to resume a stopped backfill), and every Senate journal on the list. The live cursor is
    never read or moved."""
    return _run(
        conn,
        client,
        store,
        year=year,
        kind="backfill",
        state=None,
        now=now or datetime.now(UTC),
        first_day=first_day,
    )


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    year: int | None = None,
    *,
    now: datetime | None = None,
    note: Callable[[int, int], None] | None = None,
) -> RunResult:
    """The daily run: the journals newer than the cursor. With no cursor, the run is a backfill
    (rule 5) that sets it. `note` hands the poll probe the year and the next House day the run
    reads."""
    now = now or datetime.now(UTC)
    year = year or ep.session_year(fast.local_today(now, TZ))
    cursor = load_cursor(conn, JOURNAL_SOURCE, MO).value
    conn.commit()
    state = State.load(cursor)
    if state.year != year:
        state = State(year=year)
    if note is not None:
        note(year, state.house_next)
    kind: RunKind = "live" if cursor else "backfill"
    result = _run(conn, client, store, year=year, kind=kind, state=state, now=now)
    if note is not None:
        note(year, state.house_next)  # the run advanced the next House day
    return result


# --- command line -------------------------------------------------------------------------------


class JournalsProbe:
    """The cheap check of poll mode (K-762, decision 0726): the next House journal the live run
    reads first, and the Senate journal list. The House's next day answers 404, or its error page
    served with 200, until it is posted; that is the missing state, so the posted PDF is a
    change. The Senate list has no validators, so its bytes are compared by SHA-256; a new
    journal on it is a change. The year and the next House day come from the run's cursor through
    `note` (decision 0678)."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()
        self.year: int | None = None
        self.house_next = 1

    def note(self, year: int, house_next: int) -> None:
        if (year, house_next) != (self.year, self.house_next):
            # The run stopped at this day because its PDF was not posted yet. Remember the URL as
            # missing, so the first probe that finds it posted reports a change instead of a
            # baseline.
            self.state.seen[ep.house_journal_url(year, house_next)] = None
        self.year = year
        self.house_next = house_next

    def __call__(self, client: Fetcher) -> bool:
        if self.year is None:
            return False
        changed = self.state.check(
            client,
            ep.house_journal_url(self.year, self.house_next),
            missing=lambda resp: not resp.body.startswith(b"%PDF"),
        )
        if self.state.check(client, ep.senate_journal_list_url(self.year)):
            changed = True
        return changed


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m kestrel_ingest.adapters.mo_legislature.journal"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    votes = sub.add_parser("votes", help="attach journal roll calls to stored Missouri votes")
    votes.add_argument("year", nargs="?", type=int, help="the session year (default: current)")
    votes.add_argument("--backfill", action="store_true", help="every journal, as a backfill")
    votes.add_argument("--from-day", type=int, default=1, help="the first House day (--backfill)")
    votes.add_argument("--hours", type=float, help="poll mode: stay up this many hours")
    votes.add_argument("--every", type=float, default=15.0, help="seconds between probes")
    args = parser.parse_args(argv)
    if args.backfill and not args.year:
        parser.error("--backfill needs the session year")
    if args.backfill and args.hours:
        parser.error("--hours is the live votes command, not --backfill")
    agent = live_user_agent()
    conn = LeasedConnection(lambda: connect(fast.normalizer_url()))
    if args.hours:
        probe = JournalsProbe()
        stopping, restore = fast.stop_on_sigterm()
        try:
            counts = fast.serve(
                conn,
                PoliteClient(agent),
                fast.raw_store(),
                source=JOURNAL_SOURCE,
                jurisdiction_id=MO,
                run=lambda c, f, s: run_live(c, f, s, args.year, note=probe.note),
                probe=probe,
                seconds=args.hours * 3600,
                every=args.every,
                timezone=TZ,
                stop=stopping.is_set,
            )
        finally:
            restore()
            conn.close()
        print(
            f"{JOURNAL_SOURCE}: {counts['probes']} probes, {counts['changes']} changes,"
            f" {counts['runs']} runs"
        )
        return 0
    try:
        client = PoliteClient(agent)
        if args.backfill:
            result = run_backfill(
                conn, client, fast.raw_store(), args.year, first_day=args.from_day
            )
        else:
            result = run_live(conn, client, fast.raw_store(), args.year)
    except OutOfTime as stop:
        result = stop.result
        print(f"{JOURNAL_SOURCE}: stopped for time; the next start resumes from the cursor")
    finally:
        conn.close()
    print(f"run {result.run_id} {JOURNAL_SOURCE}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
