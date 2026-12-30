"""The New Jersey roll call runner (decision 0096).

Run as `python -m kestrel_ingest.adapters.nj_njleg.live`.

With no arguments it is one pass that exits when done; with `--hours H [--every S]` it is a
K-762 poller (decision 0726) that probes the floor vote zips every 15 seconds in session and
runs a pass only when one changed. The first run for a Legislature is still a silent backfill.

Open States' New Jersey votes stop on 2025-12-22, so this runner reads floor roll calls from
the legislature's own daily vote files. It reads only the Legislatures whose bills core holds
(the Open States loader writes them), and writes each roll call with `commit_bill_votes`, the
path the Congress runner uses (rule 26).

* Each pass fetches each chamber's zip for each year of an open Legislature so far. A
  zip whose SHA-256 matches the one the cursor holds, with nothing left to retry, is done:
  nothing is stored or parsed. A changed zip is stored raw (rule 3), then parsed.
* A roll call this source stored already is left alone. `precedence.ROLL_CALL_SOURCE` names
  this feed for New Jersey, so `commit_bill_votes` retires Open States' copy of a roll call
  (same bill, chamber, date, ayes, and nays) with no second event, and the Open States load
  then adds only the roll calls this feed lacks.
* While the Legislature is current, the bill's vote API gives the printed totals, one request
  per bill with a new roll call; `reported_counts` holds them, so `counts_match` checks the
  casts. The API serves only the current Legislature; older roll calls have no printed totals.
* A Legislature it has not read before is read as a backfill run: no events, no alerts
  (rule 5). The cursor keeps the time that backfill started; a roll call from that day or
  earlier is history wherever it is first stored. Later runs are live, and a new roll call
  records vote.recorded.
* A roll call that fails is retried by later runs until `MAX_ATTEMPTS`; one whose bill core
  does not hold yet, until `MAX_NO_BILL`. Others in the same file are not held up.
* Each pass links stored casts that have no person to the legislators core now holds, by the
  printed name saved on the cast, without fetching anything.
* The two chambers' seat counts are set when missing, so elected-member thresholds have a
  number (N.J. Const. art. IV, s. I and II: 40 senators, 80 members of the Assembly).

Requests go through PoliteClient: robots.txt, the rule 13 User-Agent, and one request a second
per host shared across machines (decision 0079).
"""

from __future__ import annotations

import hashlib
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.nj_njleg import hearings
from kestrel_ingest.adapters.nj_njleg.parse import (
    SOURCE,
    TZ,
    FloorRollCall,
    Totals,
    eastern_today,
    floor_url,
    fold,
    parse_floor_zip,
    parse_totals,
    session_years,
    totals_for,
    totals_url,
    vote_name,
    vote_snap,
)
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.congress.live import _normalizer_url, _store
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.http import PoliteClient, Response, live_user_agent
from kestrel_ingest.lease import LeasedConnection
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, counts_match, link_casts_to
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.relink import fingerprint, relink_if_changed
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)

ADAPTER = "nj-njleg-votes"
NJ = jurisdiction_id(BY_ABBR["nj"])
SEATS = {"nj-upper": (40, None), "nj-lower": (80, 2)}  # seats and term years
MAX_ATTEMPTS = 12  # runs a failed roll call is retried before it is reported and dropped
MAX_NO_BILL = 84  # a week of two-hourly runs for a roll call whose bill core lacks


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


class NoBill(Exception):
    """The roll call's bill is not in core yet."""


class NoTotals(Exception):
    """The vote API does not list the roll call yet."""


@dataclass(frozen=True)
class Member:
    person_id: str
    family: str  # folded
    given: str  # folded
    chamber_id: str
    start: date
    end: date | None

    def serving(self, chamber_id: str, on: date) -> bool:
        return (
            self.chamber_id == chamber_id
            and self.start <= on
            and (self.end is None or on < self.end)
        )


class Roster:
    """New Jersey legislators in core, matched by the printed 'Last, First' name."""

    def __init__(self, members: list[Member]) -> None:
        self.members = members

    def by_name(self, raw: str, chamber_id: str, on: date) -> str | None:
        """The one legislator serving in the chamber that day with this surname, using the
        first name's initial, then the whole first name, when several share it."""
        surname, first = vote_name(raw)
        found = [m for m in self.members if m.serving(chamber_id, on) and m.family == surname]
        if len({m.person_id for m in found}) > 1 and first:
            found = [m for m in found if m.given[:1] == first[:1]]
        if len({m.person_id for m in found}) > 1 and first:
            found = [m for m in found if m.given == first]
        people = {m.person_id for m in found}
        return people.pop() if len(people) == 1 else None


def _members(conn: Any) -> list[Member]:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, p.full_name, p.family_name, p.given_name, r.chamber_id,"
        " r.start_date, r.end_date from core.people p"
        " join core.person_roles r on r.person_id = p.id"
        " where r.chamber_id in ('nj-lower', 'nj-upper')"
    )
    members = []
    for pid, full, family, given, chamber, start, end in cur.fetchall():
        parts = str(full).split()
        family = fold(family or parts[-1])
        given = fold((given or parts[0]).split()[0] if (given or parts[0]).split() else "")
        members.append(Member(pid, family, given, chamber, start, end))
    conn.commit()
    return members


@dataclass(frozen=True)
class Session:
    identifier: str  # '222'
    id: str
    years: tuple[int, int]


def _sessions(conn: Any) -> list[Session]:
    """The Legislatures whose bills core holds."""
    cur = conn.cursor()
    cur.execute(
        "select s.identifier, s.id::text from core.sessions s where s.jurisdiction_id = %s"
        " and exists (select 1 from core.bills b where b.session_id = s.id)"
        " order by s.identifier",
        (NJ,),
    )
    found = []
    for identifier, sid in cur.fetchall():
        try:
            found.append(Session(str(identifier), sid, session_years(str(identifier))))
        except ValueError:
            continue  # not a numbered Legislature
    conn.commit()
    return found


def stored_bills(
    rows: Callable[..., list[tuple[Any, ...]]], session: Session, rolls: Iterable[FloorRollCall]
) -> set[tuple[str, int]]:
    """The (bill type, number) of the bills these roll calls name that core holds in the
    session. Until K-1050 each run read every bill of each Legislature, though only the roll
    calls not yet stored (none, most runs) ask about any."""
    wanted = sorted({(r.bill.bill_type, r.bill.number) for r in rolls})
    if not wanted:
        return set()
    return {
        (r[0], int(r[1]))
        for r in rows(
            "select bill_type, base_number from core.bills where session_id = %s"
            " and (bill_type, base_number) in (select * from unnest(%s::text[], %s::int[]))",
            session.id,
            [w[0] for w in wanted],
            [w[1] for w in wanted],
        )
    }


def is_open(session: Session, today: date) -> bool:
    """A Legislature's files can still change: its two years, and the January after them."""
    return session.years[0] <= today.year <= session.years[1] or (
        today.year == session.years[1] + 1 and today.month == 1
    )


def _unique(person: dict[str, str | None]) -> dict[str, str | None]:
    """Drop a person matched by two printed names on one roll call: neither cast is theirs."""
    seen = Counter(p for p in person.values() if p)
    return {k: (p if p and seen[p] == 1 else None) for k, p in person.items()}


def _part(name: str, resp: Response) -> RawPart:
    return RawPart(name, resp.url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


@dataclass
class _Run:
    conn: Any
    store: RawStore
    client: Fetcher
    run_id: int
    kind: RunKind
    roster: Roster
    today: date
    cutoffs: dict[str, str | None]  # session -> when its backfill started
    files: dict[str, dict[str, Any]]
    retry: dict[str, dict[str, Any]]
    skip: set[str]
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)
    totals: dict[str, list[Totals]] = field(default_factory=dict)
    note: Callable[[str], None] = lambda _: None

    def get(self, name: str, key: str, url: str) -> tuple[Response, int]:
        resp = self.client.get(url)
        ids = store_raw(
            self.conn, self.store, self.run_id, RawObject(RawRef(SOURCE, key), (_part(name, resp),))
        )
        self.counts["fetched"] += 1
        return resp, ids[name]

    def _rows(self, sql: str, *args: Any) -> list[tuple[Any, ...]]:
        cur = self.conn.cursor()
        cur.execute(sql, args)
        rows = [tuple(r) for r in cur.fetchall()]
        self.conn.commit()
        return rows

    def silent(self, session: str, roll: FloorRollCall) -> bool:
        """History stays silent wherever it is first stored (rule 5). The file gives only a
        date, so a roll call from the backfill's own day counts as history."""
        if self.kind == "backfill":
            return True
        cutoff = self.cutoffs.get(session)
        if not cutoff:
            return False
        return roll.voted_on <= datetime.fromisoformat(cutoff).astimezone(ZoneInfo(TZ)).date()

    def bill_totals(self, session: Session, roll: FloorRollCall) -> list[Totals]:
        key = roll.bill.key
        if key not in self.totals:
            resp, _ = self.get("totals", f"{session.identifier}/{key}", totals_url(key, 2026))
            if resp.status != 200:
                raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
            self.totals[key] = parse_totals(resp.body)
        return self.totals[key]

    def session(self, session: Session) -> None:
        stored = {
            r[0]
            for r in self._rows(
                "select source_key from core.votes where source_key like %s",
                f"{SOURCE}:{session.identifier}:%",
            )
        }
        for year in session.years:
            if year > self.today.year:
                continue
            for house in ("A", "S"):
                self.file(session, house, year, stored)

    def file(self, session: Session, house: str, year: int, stored: set[str]) -> None:
        url = floor_url(house, year)
        self.note(url)
        state = self.files.get(url, {})
        try:
            resp = self.client.get(url)
            self.counts["fetched"] += 1
            if resp.status == 404:
                return  # the year has no votes yet
            if resp.status != 200:
                raise RuntimeError(f"{url}: HTTP {resp.status}")
            sha = hashlib.sha256(resp.body).hexdigest()
            if sha == state.get("sha") and state.get("complete"):
                self.counts["files_unchanged"] += 1
                return
            if sha == state.get("sha") and state.get("raw_id"):
                raw_id = int(state["raw_id"])  # the same bytes are stored already
            else:
                part = _part("zip", resp)
                raw = RawObject(RawRef(SOURCE, f"{session.identifier}/{house}{year}"), (part,))
                raw_id = store_raw(self.conn, self.store, self.run_id, raw)["zip"]
            rolls = parse_floor_zip(resp.body, house)
        except Exception as e:
            self.conn.rollback()
            self.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
            # Kept until a read succeeds, so a closed Legislature is read again (its backfill
            # cutoff stays, and the votes it recovers are history).
            self.files[url] = {**state, "failed": True}
            return
        complete = True
        todo = [
            r
            for r in rolls
            if (k := r.source_key(session.identifier)) not in stored and k not in self.skip
        ]
        bills = stored_bills(self._rows, session, todo)
        for roll in rolls:
            key = roll.source_key(session.identifier)
            if key in stored or key in self.skip:
                continue
            if not self.attempt(session, roll, key, raw_id, bills):
                complete = False
        self.files[url] = {"sha": sha, "raw_id": raw_id, "complete": complete}

    def attempt(
        self,
        session: Session,
        roll: FloorRollCall,
        key: str,
        raw_id: int,
        bills: set[tuple[str, int]],
    ) -> bool:
        """Write one roll call, catching its failure. False when it waits for a retry."""
        entry = self.retry.get(key, {"attempts": 0})
        attempts = int(entry["attempts"]) + 1
        try:
            if (roll.bill.bill_type, roll.bill.number) not in bills:
                raise NoBill(f"{session.identifier} {roll.bill.key} is not in core")
            self.vote(session, roll, raw_id, last_try=attempts >= MAX_ATTEMPTS)
        except Exception as e:
            self.conn.rollback()
            cap = MAX_NO_BILL if isinstance(e, NoBill) else MAX_ATTEMPTS
            self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
            if attempts >= cap:
                self.retry.pop(key, None)
                self.skip.add(key)
                self.errors.append({"ref": key, "error": f"gave up after {cap} runs"})
                return True
            self.retry[key] = {"attempts": attempts}
            return False
        self.retry.pop(key, None)
        return True

    def vote(self, session: Session, roll: FloorRollCall, raw_id: int, last_try: bool) -> None:
        totals = None
        if is_open(session, self.today):
            totals = totals_for(roll, self.bill_totals(session, roll))
            if totals is None and not last_try:
                raise NoTotals(
                    f"the vote API lists no {roll.house} {roll.action} on {roll.bill.key}"
                )
            if totals is None:
                self.counts["no_printed_totals"] += 1
        person = _unique(
            {
                name: self.roster.by_name(name, roll.chamber_id, roll.voted_on)
                for name, _ in roll.casts
            }
        )
        snap = vote_snap(roll, session.identifier, person, totals)
        if counts_match(snap) is False:
            self.counts["counts_mismatch"] += 1
        self.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            self.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=NJ,
            session_identifier=session.identifier,
            bill_type=roll.bill.bill_type,
            base_number=roll.bill.number,
            run_id=self.run_id,
            run_kind="backfill" if self.silent(session.identifier, roll) else self.kind,
            raw_object_id=raw_id,
        )
        if done is None:
            raise NoBill(f"{session.identifier} {roll.bill.key} is not in core")
        self.counts["votes_written"] += done.written
        self.counts["events"] += done.recorded


def relink(conn: Any, roster: Roster) -> int:
    """Link stored New Jersey casts that have no person, by the printed name saved on the cast,
    the chamber, and the vote date, then fill party and district from the role (decision
    0053). Fetches nothing and records no event. Returns the casts changed."""
    cur = conn.cursor()
    cur.execute(
        "select c.id::text, c.vote_id::text, c.source_member_id, v.chamber_id, v.voted_on"
        " from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key like %s and c.person_id is null and c.source_member_id <> ''",
        (f"{SOURCE}:%",),
    )
    found = [
        (cast_id, vote_id, person)
        for cast_id, vote_id, name, chamber_id, on in cur.fetchall()
        if (person := roster.by_name(name, chamber_id, on)) is not None
    ]
    twice = Counter((vote, person) for _, vote, person in found)
    changed = link_casts_to(cur, [(c, p) for c, v, p in found if twice[(v, p)] == 1])
    conn.commit()
    return changed


def _set_seats(conn: Any) -> None:
    cur = conn.cursor()
    for chamber_id, (seats, term) in SEATS.items():
        cur.execute(
            "update core.chambers set seats = %s, term_years = coalesce(term_years, %s)"
            " where id = %s and seats is null",
            (seats, term, chamber_id),
        )
    conn.commit()


def _finish(conn: Any, run: _Run) -> RunResult:
    status = "partial" if run.errors else "succeeded"
    finish_run(conn, run.run_id, status, dict(run.counts), run.errors)
    return RunResult(run.run_id, status, run.counts, run.errors)


def run_votes(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    today: date | None = None,
    with_hearings: bool = False,
    note: Callable[[str], None] | None = None,
) -> list[RunResult]:
    """One pass: a backfill run for each Legislature in core not read yet, then a live run over
    the ones already read whose files can still change or have roll calls to retry. Cursor:
    {"sessions": {"<session>": <ISO time its backfill started>}, "files": {"<zip url>": {"sha",
    "raw_id", "complete"}}, "retry": {"<source key>": {"attempts"}}, "skip": [<source key>]}."""
    day = today or eastern_today()
    cursor = load_cursor(conn, ADAPTER, NJ).value
    cutoffs: dict[str, str | None] = dict(cursor.get("sessions", {}))
    files: dict[str, dict[str, Any]] = {
        str(k): dict(v) for k, v in dict(cursor.get("files", {})).items()
    }
    retry: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in cursor.get("retry", {}).items()}
    skip: set[str] = set(cursor.get("skip", []))
    _set_seats(conn)
    sessions = _sessions(conn)
    results: list[RunResult] = []
    if not sessions:
        return results
    members = _members(conn)
    roster = Roster(members)

    def save() -> None:
        value = {"sessions": cutoffs, "files": files, "retry": retry, "skip": sorted(skip)}
        save_cursor(conn, ADAPTER, NJ, Cursor(value))
        conn.commit()

    def make(kind: RunKind) -> _Run:
        run_id = start_run(conn, ADAPTER, NJ, kind)
        return _Run(
            conn,
            store,
            client,
            run_id,
            kind,
            roster,
            day,
            cutoffs,
            files,
            retry,
            skip,
            note=note or (lambda _: None),
        )

    fresh: set[str] = set()
    for session in (s for s in sessions if s.identifier not in cutoffs):
        started = datetime.now(UTC).isoformat()
        run = make("backfill")
        try:
            run.session(session)
        except BaseException as e:
            conn.rollback()  # the failed statement aborted the transaction
            errors = [{"ref": session.identifier, "error": repr(e)}]
            finish_run(conn, run.run_id, "failed", dict(run.counts), errors)
            save()
            raise
        cutoffs[session.identifier] = started
        fresh.add(session.identifier)
        save()
        results.append(_finish(conn, run))

    def waiting(session: Session) -> bool:
        """A roll call waits for a retry, or a file failed to read."""
        prefix = f"{SOURCE}:{session.identifier}:"
        failed = any(
            files.get(floor_url(house, year), {}).get("failed")
            for year in session.years
            for house in ("A", "S")
        )
        return failed or any(k.startswith(prefix) for k in retry)

    run = make("live")
    try:
        for session in sessions:
            if session.identifier in fresh:
                continue
            if is_open(session, day) or waiting(session):
                run.session(session)
        relink_if_changed(
            conn,
            ADAPTER,
            NJ,
            fingerprint(members),
            run.counts,
            run.errors,
            lambda: relink(conn, roster),
        )
    except BaseException as e:
        conn.rollback()  # the failed statement aborted the transaction
        finish_run(conn, run.run_id, "failed", dict(run.counts), [{"ref": "", "error": repr(e)}])
        save()
        raise
    save()
    results.append(_finish(conn, run))
    if with_hearings:
        now = datetime.now(UTC)
        land = fast.local_today(now, TZ)
        results.append(
            fast.run_cycle(
                conn,
                client,
                store,
                source=f"{SOURCE}-hearings",
                jurisdiction_id=NJ,
                kind="live",
                now=now,
                today=land,
                session=fast.in_session(conn, NJ, land),
                work=lambda ctx: hearings.step(ctx, live=True),
            )
        )
    return results


class VotesProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of each floor vote
    zip the run reads, with its validators and last SHA-256 kept in memory. The run tells the
    probe which files it is reading (`note`), so the probe watches exactly the open Legislatures'
    files and nothing else. The files are small and rebuilt each morning, and an unchanged one
    answers 304, so a quiet poll costs headers only."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()
        self.urls: list[str] = []

    def note(self, url: str) -> None:
        if url not in self.urls:
            self.urls.append(url)

    def __call__(self, client: Fetcher) -> bool:
        return self.state.changed(client, self.urls)


def main(argv: list[str]) -> int:
    options = fast.probe_args(argv)
    if argv and options is None:
        print(
            "usage: python -m kestrel_ingest.adapters.nj_njleg.live [--hours H [--every S]]",
            file=sys.stderr,
        )
        return 2
    agent = live_user_agent()
    if options is not None:
        hours, every = options
        probe = VotesProbe()
        conn = LeasedConnection(lambda: connect(_normalizer_url()))
        stopping, restore = fast.stop_on_sigterm()
        try:
            counts = fast.serve(
                conn,
                PoliteClient(agent),
                _store(),
                source=ADAPTER,
                jurisdiction_id=NJ,
                run=lambda c, cl, s: run_votes(c, cl, s, with_hearings=True, note=probe.note),
                probe=probe,
                seconds=hours * 3600,
                every=every,
                timezone=TZ,
                idle=7200.0,  # the old two-hourly vote cron, between sessions
                stop=stopping.is_set,
            )
        finally:
            restore()
            conn.close()
        print(
            f"{ADAPTER}: {counts['probes']} probes, {counts['changes']} changes,"
            f" {counts['runs']} runs"
        )
        return 0
    conn = connect(_normalizer_url())
    try:
        results = run_votes(conn, PoliteClient(agent), _store(), with_hearings=True)
    finally:
        conn.close()
    for result in results:
        print(f"run {result.run_id} {ADAPTER}: {result.status} {dict(result.counts)}")
        for error in result.errors[:50]:
            print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
