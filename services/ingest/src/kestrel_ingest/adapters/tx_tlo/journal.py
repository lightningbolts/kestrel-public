"""Texas member votes from the House and Senate journals (K-354, decision 0425).

    python -m kestrel_ingest.adapters.tx_tlo.journal votes
    python -m kestrel_ingest.adapters.tx_tlo.journal votes <session> --backfill
        [--chamber upper|lower] [--dry-run]

Texas roll calls reach Kestrel from Open States, which reads the same journals and gets two
things wrong: it splits the House's list labels into names ("Present, not voting — Mr.
Speaker(C)" gives a cast "Present"; "Absent, Excused — ..." a cast "Absent"), so a House roll
call has one not-voting cast more than its tally and fails the vote-sum check; and it stores no
casts for a Senate roll call whose yeas the journal leaves unnamed (a vote with no nays, or
"(Same as previous roll call)"). This runner reads the journals (`journals.py`) and attaches each
roll call's casts to the vote already stored for it, without a second vote and without an alert:

1. **Which journals.** Only the days of live Texas floor roll calls of another source that need
   them: a roll call with no casts, or one whose casts fail the vote-sum check. A Senate journal
   is found by its date (`89RSJ04-08-F.HTM`, then its continuation `-F1`). A House journal is
   found by its day number, so the runner keeps an index of the House journals it has read (URL
   to date) in its cursor ('tx-tlo-journal'), walks the day numbers from the last one it knows
   until the House has posted no more, and tries a day's continuation (`CFINAL`) for a date the
   day journals do not cover.
2. **Fetching once.** A journal already stored (`ingest.raw_objects.source` 'tx-tlo-journal') is
   read back from the raw store and never fetched again; a new one is stored raw before it is
   parsed (rule 3). A journal the site does not have (a 404) is remembered and not asked for
   again once its date is more than `PENDING_DAYS` old. So a second backfill fetches nothing.
3. **Matching.** A roll call is attached only to a live vote of another source on the same day,
   in the same chamber, with the same ayes and nays: on the same bill, or, when no stored vote is
   on its bill, the one stored vote of the day with that tally when the journal also has one
   roll call with it. One stored vote takes one roll call. A roll call with no such vote is
   counted and left alone: the journal never adds a roll call of its own. A roll call whose names
   do not add up to its printed counts is not written either: the stored copy stays as it is.
4. **Writing.** The matched roll calls go through `commit_bill_votes` under the journal's own
   source. `precedence.ROLL_CALL_SOURCE` names it for Texas, so the journal's row takes over Open
   States' copy (decision 0095): the copy is retired and points at it, a copy held for the count
   check is released, and Open States then skips that roll call on its next import. The row
   keeps the stored vote's motion, kind, direction, threshold and result; only the casts and the
   journal's own counts are new. Names are linked to members by the shared matcher.

`--backfill` reads the journals of every day in the session that needs them as a `backfill` run
(no events, no deliveries, rule 5). The daily run does the same for the watched sessions'
roll calls of the last `LIVE_DAYS` days, as a `live` run; it never records an event either,
because every roll call it attaches was announced by its first source.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.tx_tlo.journals import (
    BillRef,
    Journal,
    RollCall,
    ShapeChanged,
    parse_journal,
)
from kestrel_ingest.adapters.tx_tlo.live import watched_sessions
from kestrel_ingest.adapters.tx_tlo.parse import LOWER, TX, TZ, UPPER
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

JOURNAL_SOURCE = "tx-tlo-journal"  # raw_objects.source and cursor (precedence.ROLL_CALL_SOURCE)
HOUSE_SITE = "https://journals.house.texas.gov"
SENATE_SITE = "https://journals.senate.texas.gov"
PENDING_DAYS = 14  # a journal missing for a younger date is asked for again
LIVE_DAYS = 30  # how far back the daily run looks for roll calls that need a journal
MAX_HOUSE_DAYS = 200  # a stop for the House day numbers, far past any session's last day


# --- addresses ----------------------------------------------------------------------------------


def _part(session: str, called: str) -> str:
    """The session as the file names spell it: '89R', or '89C1' (House) / '89S1' (Senate)."""
    return session if session.endswith("R") else f"{session[:2]}{called}{session[2:]}"


def house_url(session: str, day: int, continued: bool = False) -> str:
    end = "CFINAL" if continued else "FINAL"
    return f"{HOUSE_SITE}/HJRNL/{session}/HTML/{_part(session, 'C')}DAY{day:02d}{end}.HTM"


def senate_url(session: str, day: date, continued: bool = False) -> str:
    end = "F1" if continued else "F"
    return f"{SENATE_SITE}/SJRNL/{session}/HTML/{_part(session, 'S')}SJ{day:%m-%d}-{end}.HTM"


# --- the index (the cursor) ---------------------------------------------------------------------


@dataclass
class Index:
    """What the runner knows of one session's journals, kept in the cursor ('tx-tlo-journal',
    Texas) under the session code: the date of each House journal read (URL -> date), the House
    day numbers read so far, the date the walk last found the next House day not posted, and the
    journals the site does not have (URL -> date asked)."""

    house: dict[str, str] = field(default_factory=dict)
    house_days: int = 0  # the last House day number read
    house_end: str | None = None  # the day a walk last found day house_days + 1 not posted
    missing: dict[str, str] = field(default_factory=dict)
    senate_roster: list[str] = field(default_factory=list)  # every senator, as last named

    @classmethod
    def load(cls, value: dict[str, Any]) -> Index:
        return cls(
            house={str(k): str(v) for k, v in (value.get("house") or {}).items()},
            house_days=int(value.get("house_days") or 0),
            house_end=value.get("house_end"),
            missing={str(k): str(v) for k, v in (value.get("missing") or {}).items()},
            senate_roster=[str(n) for n in value.get("senate_roster") or []],
        )

    def dump(self) -> dict[str, Any]:
        return {
            "house": self.house,
            "house_days": self.house_days,
            "house_end": self.house_end,
            "missing": self.missing,
            "senate_roster": self.senate_roster,
        }

    def house_urls(self, day: date) -> list[str]:
        return sorted(u for u, d in self.house.items() if d == day.isoformat())

    def last_house_date(self) -> date | None:
        return max((date.fromisoformat(d) for d in self.house.values()), default=None)


# --- the stored votes a journal's roll calls may take ------------------------------------------


@dataclass
class Stored:
    vote_id: str
    source_key: str
    bill: BillRef
    aye: int
    nay: int
    ours: bool
    motion: str
    motion_kind: str
    direction: int | None
    threshold: str
    result: str | None
    taken: bool = False


# Live floor roll calls of Texas in one session, chamber and day, with their bill.
_STORED = """
select v.id::text, v.source_key, b.bill_type, b.base_number, v.reported_counts,
       coalesce(r.source = %s, false), v.motion, v.motion_kind, v.direction, v.threshold, v.result
  from core.votes v
  join core.bills b on b.id = v.bill_id
  join core.sessions s on s.id = v.session_id
  left join ingest.raw_objects r on r.id = v.raw_object_id
 where s.jurisdiction_id = %s and s.identifier = %s and v.chamber_id = %s and v.voted_on = %s
   and v.removed_at is null and v.committee_id is null and v.record_kind = 'roll_call'
 order by v.id
"""


def stored_votes(conn: Any, session: str, chamber_id: str, day: date) -> list[Stored]:
    cur = conn.cursor()
    cur.execute(_STORED, (JOURNAL_SOURCE, TX, session, chamber_id, day))
    out: list[Stored] = []
    for row in cur.fetchall():
        counts = json.loads(row[4]) if isinstance(row[4], str) else row[4] or {}
        _, _, _, aye, nay = vote_identity(chamber_id, day, None, counts)
        out.append(
            Stored(
                str(row[0]),
                row[1],
                BillRef(row[2], int(row[3])),
                aye,
                nay,
                bool(row[5]),
                row[6],
                row[7],
                row[8],
                row[9],
                row[10],
            )
        )
    conn.commit()
    return out


# The (chamber, day) pairs of a session whose live roll calls of another source need a journal:
# no casts, or casts that fail the vote-sum check.
_TARGETS = """
select v.chamber_id, v.voted_on
  from core.votes v
  join core.sessions s on s.id = v.session_id
  left join ingest.raw_objects r on r.id = v.raw_object_id
 where s.jurisdiction_id = %s and s.identifier = %s and v.chamber_id = any(%s)
   and v.voted_on >= %s
   and v.removed_at is null and v.committee_id is null and v.record_kind = 'roll_call'
   and v.bill_id is not null and r.source is distinct from %s
   and (v.counts_match is false
        or not exists (select 1 from core.vote_casts c where c.vote_id = v.id))
 group by v.chamber_id, v.voted_on
 order by v.voted_on, v.chamber_id
"""


def targets(conn: Any, session: str, chambers: list[str], since: date) -> list[tuple[str, date]]:
    cur = conn.cursor()
    cur.execute(_TARGETS, (TX, session, chambers, since, JOURNAL_SOURCE))
    out = [(str(r[0]), r[1]) for r in cur.fetchall()]
    conn.commit()
    return out


def _tally(rc: RollCall) -> tuple[int, int]:
    return rc.counts.get("aye", 0), rc.counts.get("nay", 0)


def match(roll_calls: list[RollCall], stored: list[Stored]) -> list[tuple[RollCall, Stored]]:
    """Each roll call with the stored vote it attaches to: this source's own row (a journal read
    again); else the first untaken vote of another source on its bill with its ayes and nays;
    else the day's one untaken vote with that tally, when the journal has one roll call with it.
    One stored vote takes one roll call."""
    own = {s.source_key: s for s in stored if s.ours}
    out: list[tuple[RollCall, Stored]] = []
    rest: list[RollCall] = []
    for rc in roll_calls:
        if rc.source_key in own:
            out.append((rc, own[rc.source_key]))
            continue
        for s in stored:
            if not s.ours and not s.taken and s.bill == rc.bill and (s.aye, s.nay) == _tally(rc):
                s.taken = True
                out.append((rc, s))
                break
        else:
            rest.append(rc)
    in_journal = Counter(_tally(rc) for rc in roll_calls)
    for rc in rest:
        if in_journal[_tally(rc)] != 1:
            continue
        free = [s for s in stored if not s.ours and not s.taken and (s.aye, s.nay) == _tally(rc)]
        if len(free) == 1:
            free[0].taken = True
            out.append((rc, free[0]))
    return out


def vote_snap(rc: RollCall, s: Stored) -> VoteSnap:
    """The roll call as the journal prints it, under the stored vote's motion and kind."""
    return VoteSnap(
        source_key=rc.source_key,
        chamber_id=rc.chamber_id,
        voted_on=rc.voted_on,
        motion=s.motion,
        motion_kind=s.motion_kind,  # type: ignore[arg-type]
        direction=s.direction,  # type: ignore[arg-type]
        threshold=s.threshold,  # type: ignore[arg-type]
        result=s.result,  # type: ignore[arg-type]
        reported_counts=rc.counts,
        casts=rc.casts,
    )


# --- one run ------------------------------------------------------------------------------------


def _sha(body: bytes) -> bytes:
    return hashlib.sha256(body).digest()


@dataclass
class _Run(RunContext):
    sessions: list[str] = field(default_factory=list)
    chambers: list[str] = field(default_factory=list)
    since: date = date.min
    dry_run: bool = False
    cursor: dict[str, Any] = field(default_factory=dict)
    done: dict[str, Journal | None] = field(default_factory=dict)  # journals read in this run

    # --- the index ---

    def index(self, session: str) -> Index:
        return Index.load(self.cursor.get(session) or {})

    def save(self, session: str, index: Index) -> None:
        self.cursor[session] = index.dump()
        if not self.dry_run:
            save_cursor(self.conn, JOURNAL_SOURCE, TX, Cursor(self.cursor))
            self.conn.commit()

    # --- one journal ---

    def _stored(self, url: str) -> tuple[int, bytes] | None:
        """The newest stored copy of the journal at `url`: its raw row and its bytes."""
        cur = self.conn.cursor()
        cur.execute(
            "select id, object_key from ingest.raw_objects where source = %s and url = %s"
            " order by id desc limit 1",
            (JOURNAL_SOURCE, url),
        )
        row = cur.fetchone()
        self.conn.commit()
        if row is None:
            return None
        return int(row[0]), self.store.get(row[1])

    def _keep(self, part: RawPart, key: str) -> int:
        """Store a fetched journal (rule 3): one raw row, reusing a stored row with the same
        bytes (rule 4)."""
        cur = self.conn.cursor()
        cur.execute(
            "select id from ingest.raw_objects where source = %s and url = %s and sha256 = %s"
            " order by id desc limit 1",
            (JOURNAL_SOURCE, part.url, _sha(part.body)),
        )
        row = cur.fetchone()
        self.conn.commit()
        if row is not None:
            return int(row[0])
        return self.sink(RawObject(RawRef(JOURNAL_SOURCE, key, {}), (part,)))["journal"]

    def load(self, url: str, index: Index, day: date | None) -> tuple[int | None, bytes] | None:
        """The journal's raw row (None on a dry run) and bytes: the stored copy, else a fetch.
        None when the site does not have it; a miss for a date older than PENDING_DAYS (or
        an unknown date) is remembered so it is not asked for again."""
        if url in index.missing:
            return None
        stored = self._stored(url)
        if stored is not None:
            self.counts["journals_stored"] += 1
            return stored
        resp = self.client.get(url)
        if resp.status == 404:
            self.counts["journals_not_posted"] += 1
            if day is None or self.today - day > timedelta(days=PENDING_DAYS):
                index.missing[url] = self.today.isoformat()
            return None
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        self.counts["journals_fetched"] += 1
        part = fast.part_of("journal", resp)
        if self.dry_run:
            return None, part.body
        return self._keep(part, url.rsplit("/", 1)[-1]), part.body

    def read(
        self,
        session: str,
        url: str,
        chamber_id: str,
        index: Index,
        day: date | None,
        roster: tuple[str, ...] = (),
    ) -> Journal | None:
        """Load, parse and write one journal. None when it is missing, failed or unreadable
        (the error stands in the run log). A journal is read once per run."""
        if url in self.done:
            return self.done[url]
        journal = self._read(session, url, chamber_id, index, day, roster)
        self.done[url] = journal
        return journal

    def _read(
        self,
        session: str,
        url: str,
        chamber_id: str,
        index: Index,
        day: date | None,
        roster: tuple[str, ...],
    ) -> Journal | None:
        try:
            got = self.load(url, index, day)
        except Exception as e:
            self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
            return None
        if got is None:
            return None
        raw_id, body = got
        try:
            journal = parse_journal(body, chamber_id, roster)
        except (ShapeChanged, ValueError) as e:
            # Stored raw (rule 3); a later backfill reads it again once the parser is fixed.
            self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
            return None
        self.counts["journals_read"] += 1
        self.write(session, url, journal, raw_id)
        return journal

    def write(self, session: str, url: str, journal: Journal, raw_id: int | None) -> None:
        stem = url.rsplit("/", 1)[-1].removesuffix(".HTM")
        roll_calls = [rc.keyed(session, stem) for rc in journal.roll_calls]
        self.counts["roll_calls"] += len(roll_calls)
        good = [rc for rc in roll_calls if not rc.count_failed]
        for rc in roll_calls:
            if rc.count_failed:
                self.counts["roll_calls_count_failed"] += 1
                self.errors.append(
                    {"ref": rc.source_key, "error": "names do not add up to the printed counts"}
                )
        matched = match(good, stored_votes(self.conn, session, journal.chamber_id, journal.day))
        self.counts["roll_calls_matched"] += len(matched)
        self.counts["roll_calls_unmatched"] += len(good) - len(matched)
        if self.dry_run:
            return
        by_bill: dict[BillRef, list[VoteSnap]] = defaultdict(list)
        for rc, s in matched:
            by_bill[s.bill].append(vote_snap(rc, s))
        for bill, votes in by_bill.items():
            done = commit_bill_votes(
                self.conn,
                votes,
                source=JOURNAL_SOURCE,
                jurisdiction_id=TX,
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

    # --- the two chambers ---

    def senate(self, session: str, day: date, index: Index) -> None:
        """The day's journal and its continuation. A journal that continues a legislative day
        after a recess prints no roll call; it takes every senator from the last journal that
        named them all."""
        for continued in (False, True):
            roster = tuple(index.senate_roster)
            url = senate_url(session, day, continued)
            journal = self.read(session, url, UPPER, index, day, roster)
            if journal is not None and journal.roster:
                index.senate_roster = list(journal.roster)

    def walk_house(self, session: str, index: Index) -> None:
        """Read the House day journals after the last one known until one is not posted."""
        n = index.house_days + 1
        while n < MAX_HOUSE_DAYS:
            url = house_url(session, n)
            journal = self.read(session, url, LOWER, index, None)
            if journal is None:
                if url in index.missing:
                    index.missing.pop(url)  # the next day may be posted later
                if not any(e["ref"] == url for e in self.errors):
                    index.house_end = self.today.isoformat()
                break
            index.house[url] = journal.day.isoformat()
            index.house_days = n
            self.save(session, index)
            n += 1

    def house_continuation(self, session: str, day: date, index: Index) -> None:
        """For a date no day journal covers: the continuation of the last day before it."""
        before = [
            (d, u) for u, d in index.house.items() if d < day.isoformat() and "CFINAL" not in u
        ]
        if not before:
            return
        last = max(before)[1]
        n = int(last.rsplit("DAY", 1)[1].removesuffix("FINAL.HTM"))
        url = house_url(session, n, True)
        if url in index.house:
            return
        journal = self.read(session, url, LOWER, index, day)
        if journal is not None:
            index.house[url] = journal.day.isoformat()

    def house(self, session: str, days: list[date], index: Index) -> None:
        """The House journals of `days`. The day numbers are walked when a date is later than
        every journal known, at most once a day: the House posts a journal days after it sits,
        so a walk that found no new day yesterday may find one today."""
        last = index.last_house_date()
        ended = date.fromisoformat(index.house_end) if index.house_end else None
        if days and (last is None or max(days) > last) and (ended is None or ended < self.today):
            self.walk_house(session, index)
        for day in days:
            urls = index.house_urls(day)
            if not urls:
                self.house_continuation(session, day, index)
                urls = index.house_urls(day)
                if not urls:
                    self.counts["house_days_without_journal"] += 1
            for url in urls:
                self.read(session, url, LOWER, index, day)
            self.save(session, index)

    def read_session(self, session: str) -> None:
        index = self.index(session)
        wanted = targets(self.conn, session, self.chambers, self.since)
        self.counts["days_needing_journals"] += len(wanted)
        house_days = [d for c, d in wanted if c == LOWER]
        for chamber_id, day in wanted:
            if chamber_id == UPPER:
                self.senate(session, day, index)
                self.save(session, index)
        if house_days:
            self.house(session, house_days, index)
        self.save(session, index)


def _run(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    sessions: list[str],
    chambers: list[str],
    since: date,
    kind: RunKind,
    now: datetime,
    dry_run: bool = False,
) -> RunResult:
    today = fast.local_today(now, TZ)
    cursor = dict(load_cursor(conn, JOURNAL_SOURCE, TX).value)
    conn.commit()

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
            sessions=sessions,
            chambers=chambers,
            since=since,
            dry_run=dry_run,
            cursor=cursor,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        for session in sessions:
            ctx.read_session(session)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=JOURNAL_SOURCE,
        jurisdiction_id=TX,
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
    session: str,
    *,
    chambers: tuple[str, ...] = (UPPER, LOWER),
    dry_run: bool = False,
    now: datetime | None = None,
) -> RunResult:
    """Every day of the session whose roll calls need a journal, as a backfill run (rule 5).
    A dry run fetches and parses, and stores and writes nothing."""
    return _run(
        conn,
        client,
        store,
        sessions=[session],
        chambers=list(chambers),
        since=date.min,
        kind="backfill",
        now=now or datetime.now(UTC),
        dry_run=dry_run,
    )


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult:
    """The daily run: the watched sessions' roll calls of the last LIVE_DAYS days."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    return _run(
        conn,
        client,
        store,
        sessions=watched_sessions(conn, today),
        chambers=[UPPER, LOWER],
        since=today - timedelta(days=LIVE_DAYS),
        kind="live",
        now=now,
    )


# --- command line -------------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.adapters.tx_tlo.journal")
    sub = parser.add_subparsers(dest="command", required=True)
    votes = sub.add_parser("votes", help="attach journal roll calls to stored Texas votes")
    votes.add_argument("session", nargs="?", help="the session code, 89R (--backfill)")
    votes.add_argument("--backfill", action="store_true", help="every day that needs a journal")
    votes.add_argument("--chamber", choices=("upper", "lower"), help="one chamber (--backfill)")
    votes.add_argument("--dry-run", action="store_true", help="fetch and parse; write nothing")
    args = parser.parse_args(argv)
    if args.backfill and not args.session:
        parser.error("--backfill needs the session code")
    if (args.chamber or args.dry_run) and not args.backfill:
        parser.error("--chamber and --dry-run go with --backfill")
    agent = live_user_agent()
    conn = LeasedConnection(lambda: connect(fast.normalizer_url()))
    try:
        client = PoliteClient(agent)
        if args.backfill:
            chambers = (f"tx-{args.chamber}",) if args.chamber else (UPPER, LOWER)
            result = run_backfill(
                conn,
                client,
                fast.raw_store(),
                args.session,
                chambers=chambers,
                dry_run=args.dry_run,
            )
        else:
            result = run_live(conn, client, fast.raw_store())
    except OutOfTime as stop:
        result = stop.result
        print(f"{JOURNAL_SOURCE}: stopped for time; the next start resumes")
    finally:
        conn.close()
    print(f"run {result.run_id} {JOURNAL_SOURCE}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
