"""The Oklahoma House floor vote runner (K-152, decision 0178).

    python -m kestrel_ingest.adapters.ok_okhouse.live

Open States owns Oklahoma's bills; this runner adds the House's own floor roll calls, minutes
after the vote, and outranks Open States for them (`precedence.ROLL_CALL_SOURCE`, decision
0095): a roll call Open States stored first is taken over without a second alert, and Open
States then skips it.

Each start reads the vote list, `former.okhouse.gov/Legislation/ShowVotes.aspx` (one request,
about 120 KB). The page is the same bytes until a vote is added, so an unchanged list (same
SHA-256) is not stored again (rule 4). A changed list is stored raw before it is parsed
(rule 3). The House numbers its roll calls through the whole Legislature (OKH00001 to OKH01971
in the 60th), so the list's highest number says which files are new, and a number the list has
already scrolled past (the runner was off) is fetched by its own URL. Each new roll call file,
`/<NN>LEG/OKH<rcs>.TXT`, is stored raw, parsed, checked to add up, and written with
`commit_bill_votes` (rule 26), which records `vote.recorded` with the action and result
("THIRD READING PASSED").

* The first run (no cursor) is a backfill: it writes the roll calls the list shows now, with
  no events and no deliveries (rule 5). Older roll calls stay with Open States, which already
  holds them. Live runs go on from the list's highest number.
* A file that is missing, fails to parse, or names a bill core does not hold yet goes on the
  retry list, read first by later live runs, until `MAX_ATTEMPTS`; then it is reported.
* A vote on no measure (a rules motion, a motion on an amendment) is counted and skipped.
* A new Legislature (the list's heading changes) starts again at roll call 1, live.
* Stored casts with no person are linked when the House roster in core changes (decision
  0139).

In session, every cron start polls; out of session, once a day (decision 0149, section 1).
Requests go through PoliteClient: robots.txt (the host has none), the rule 13 User-Agent, and
one request a second per host.
"""

from __future__ import annotations

import hashlib
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.ok_okhouse import hearings
from kestrel_ingest.adapters.ok_okhouse.parse import (
    CHAMBER,
    LIST_URL,
    SEATS,
    SOURCE,
    TZ,
    RollCall,
    ShapeChanged,
    measure_of,
    parse_roll_call,
    parse_vote_list,
    roll_call_url,
    source_key,
    vote_snap,
)
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, link_casts_to
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.relink import fingerprint, relink_if_changed
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

OK = jurisdiction_id(BY_ABBR["ok"])
LIVE_BUDGET = 120  # new roll call files a live run reads beyond its retries
MAX_ATTEMPTS = 6  # runs a roll call is retried before it is reported and dropped
# The Speaker votes as "Mr. Speaker". The Speaker of each Legislature, by surname, so the cast
# links to the member. Add the next Speaker when the House elects one (the first day of the
# 61st Legislature, January 2027); until then the Speaker's cast stays unlinked.
SPEAKERS = {60: "Hilbert"}


def legislature_years(legislature: int) -> tuple[int, int]:
    """The 1st Legislature sat in 1907 and 1908, so the 60th sits in 2025 and 2026."""
    first = 1907 + 2 * (legislature - 1)
    return first, first + 1


def roll_file(rcs: int) -> str:
    return f"OKH{rcs:05d}.TXT"


# --- the House roster in core ------------------------------------------------------------------


def fold(name: str) -> str:
    """A name for matching: accents dropped, lower case, hyphens as spaces, spaces collapsed."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(plain.replace("-", " ").replace("’", "'").lower().split())


@dataclass(frozen=True)
class Member:
    person_id: str
    family: str  # folded
    full: str  # folded
    initial: str
    start: date
    end: date | None

    def serving(self, on: date) -> bool:
        return self.start <= on and (self.end is None or on < self.end)


def printed_name(raw: str, legislature: int) -> tuple[str, str | None]:
    """A printed name as (surname, first initial): 'West (T)' -> ('west', 't'),
    'Crosswhite Hader' -> ('crosswhite hader', None), 'Mr. Speaker' -> the Speaker."""
    if fold(raw) in ("mr. speaker", "madam speaker"):
        return fold(SPEAKERS.get(legislature, raw)), None
    m = re.fullmatch(r"(.+?)\s*\(([A-Za-z])\)", raw.strip())
    if m:
        return fold(m[1]), m[2].lower()
    return fold(raw), None


class Roster:
    """Oklahoma representatives in core, matched by printed surname, with the initial the House
    prints when two members share one ('Caldwell (C)', 'Caldwell (T)')."""

    def __init__(self, members: list[Member]) -> None:
        self.members = members

    def by_name(self, raw: str, legislature: int, on: date) -> str | None:
        surname, initial = printed_name(raw, legislature)
        serving = [m for m in self.members if m.serving(on)]
        found = [m for m in serving if m.family == surname]
        if not found:
            found = [m for m in serving if m.full.endswith(" " + surname)]
        if len({m.person_id for m in found}) > 1 and initial:
            found = [m for m in found if m.initial == initial]
        people = {m.person_id for m in found}
        return people.pop() if len(people) == 1 else None

    def people(self, names: Iterable[str], legislature: int, on: date) -> dict[str, str | None]:
        """Each printed name's person. A person matched by two names on one roll call gets
        neither: one person never has two casts on one vote."""
        person = {name: self.by_name(name, legislature, on) for name in names}
        seen = Counter(p for p in person.values() if p)
        return {k: (p if p and seen[p] == 1 else None) for k, p in person.items()}


def _roster(conn: Any) -> Roster:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, p.full_name, p.family_name, p.given_name, r.start_date, r.end_date"
        " from core.people p join core.person_roles r on r.person_id = p.id"
        " where r.chamber_id = %s",
        (CHAMBER,),
    )
    members = []
    for pid, full, family, given, start, end in cur.fetchall():
        family = family or full.split()[-1]
        members.append(Member(pid, fold(family), fold(full), fold(given or full)[:1], start, end))
    conn.commit()
    return Roster(sorted(members, key=repr))


def relink(conn: Any, roster: Roster) -> int:
    """Link stored Oklahoma House casts that have no person, by the printed name saved on the
    cast and the vote's date. Fetches nothing and records no event."""
    cur = conn.cursor()
    cur.execute(
        "select v.id::text, v.source_key, v.voted_on, c.id::text, c.source_member_id"
        " from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key like %s and c.person_id is null and c.source_member_id <> ''",
        (f"{SOURCE}:%",),
    )
    by_vote: dict[str, list[tuple[str, str, int, date]]] = {}
    for vote_id, key, on, cast_id, name in cur.fetchall():
        by_vote.setdefault(vote_id, []).append((cast_id, name, int(key.split(":")[1]), on))
    found = []
    for casts in by_vote.values():
        legislature, on = casts[0][2], casts[0][3]
        people = roster.people([name for _, name, _, _ in casts], legislature, on)
        found += [(cast_id, p) for cast_id, name, _, _ in casts if (p := people[name])]
    changed = link_casts_to(cur, found)
    conn.commit()
    return changed


# --- which session holds the bill --------------------------------------------------------------


def bill_session(conn: Any, roll: RollCall, bill_type: str, base_number: int) -> str | None:
    """The session the roll call's bill is stored under. A regular session's bill is keyed by
    the Legislature's two-year term ('2025-2026', decision 0389), as Open States now writes it;
    a special session's ('2025S1') by the special session whose dates cover the vote. Before
    the stored copies are merged a bill can still sit in a year ('2025', '2026'): the term
    wins, then the vote's own year, then the Legislature's other year."""
    cur = conn.cursor()
    cur.execute(
        "select s.identifier, s.kind, s.start_date, s.end_date from core.bills b"
        " join core.sessions s on s.id = b.session_id where b.jurisdiction_id = %s"
        " and b.bill_type = %s and b.base_number = %s and b.removed_at is null",
        (OK, bill_type, base_number),
    )
    rows = cur.fetchall()
    conn.commit()
    years = {str(y) for y in legislature_years(roll.legislature)}
    on = roll.voted_at.date()
    ranked = []
    for identifier, kind, start, end in rows:
        identifier = str(identifier)
        special = kind == "special"
        if identifier[:4] not in years or special != roll.special:
            continue
        covers = start is not None and start <= on and (end is None or on <= end)
        if special:
            rank = 0 if covers else 2
        else:
            rank = 0 if kind == "biennium" else 1 if identifier == str(on.year) else 2
        ranked.append((rank, identifier))
    return min(ranked)[1] if ranked else None


# --- the run -----------------------------------------------------------------------------------


class Retry(Exception):
    """A roll call to read again on a later run."""


def _stored(conn: Any, key: str) -> bool:
    cur = conn.cursor()
    cur.execute("select 1 from core.votes where source_key = %s", (key,))
    found = cur.fetchone() is not None
    conn.commit()
    return found


def _set_seats(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute(
        "update core.chambers set seats = %s, term_years = coalesce(term_years, 2)"
        " where id = %s and seats is null",
        (SEATS, CHAMBER),
    )
    conn.commit()


@dataclass
class _Votes:
    ctx: RunContext
    roster: Roster
    legislature: int
    kind: RunKind
    since: datetime  # when the backfill ran: a roll call taken before it is history

    def read(self, rcs: int) -> None:
        """Read, store, and write one roll call. Raises Retry to try again later."""
        ctx = self.ctx
        key = source_key(self.legislature, rcs)
        if _stored(ctx.conn, key):
            ctx.counts["votes_already_stored"] += 1
            return
        url = roll_call_url(self.legislature, roll_file(rcs))
        resp = ctx.client.get(url)
        if resp.status == 404:
            raise Retry(f"{url}: HTTP 404")
        if resp.status != 200:
            raise Retry(f"{url}: HTTP {resp.status}")
        ids = ctx.sink(
            RawObject(
                RawRef(SOURCE, f"{self.legislature}LEG/{roll_file(rcs)}"),
                (fast.part_of("vote", resp),),
            )
        )
        ctx.counts["roll_calls_fetched"] += 1
        try:
            roll = parse_roll_call(resp.body)
        except ShapeChanged as e:
            raise Retry(f"{url}: {e}") from e
        if roll.rcs != rcs or roll.legislature != self.legislature:
            raise Retry(f"{url}: the file is roll call {roll.legislature}/{roll.rcs}")
        if roll.measure is None:
            ctx.counts["no_measure"] += 1
            return
        measure = measure_of(roll.measure)
        session = bill_session(ctx.conn, roll, measure.bill_type, measure.base_number)
        if session is None:
            raise Retry(
                f"{measure.identifier} of the {self.legislature}th Legislature is not in core"
            )
        names = dict.fromkeys(name for name, _ in roll.casts)
        people = self.roster.people(names, self.legislature, roll.voted_at.date())
        snap = vote_snap(roll, people)
        # History is silent wherever it is first stored (rule 5): a backfill run, or a retried
        # roll call taken before the backfill ran.
        kind: RunKind = "backfill" if roll.voted_at < self.since else self.kind
        ctx.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            ctx.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=OK,
            session_identifier=session,
            bill_type=measure.bill_type,
            base_number=measure.base_number,
            run_id=ctx.run_id,
            run_kind=kind,
            raw_object_id=ids["vote"],
        )
        if done is None:
            raise Retry(f"{measure.identifier} ({session}) is not in core")
        ctx.counts["changed"] += done.written
        ctx.counts["events"] += done.recorded

    def attempt(self, rcs: int, pending: dict[str, int]) -> None:
        """Read one roll call; on failure, count an attempt in `pending`, or give up."""
        try:
            self.read(rcs)
        except Retry as e:
            self.ctx.conn.rollback()
            attempts = int(pending.get(str(rcs), 0)) + 1
            self.ctx.errors.append({"ref": roll_file(rcs), "error": str(e)})
            if attempts >= MAX_ATTEMPTS:
                pending.pop(str(rcs), None)
                self.ctx.errors.append(
                    {"ref": roll_file(rcs), "error": f"gave up after {MAX_ATTEMPTS} runs"}
                )
            else:
                pending[str(rcs)] = attempts
            return
        pending.pop(str(rcs), None)


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor: dict[str, Any] = dict(load_cursor(conn, SOURCE, OK).value)
    session = fast.in_session(conn, OK, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("ok-okhouse"),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"
    _set_seats(conn)
    roster = _roster(conn)

    def work(ctx: RunContext) -> None:
        resp = ctx.client.get(LIST_URL)
        if resp.status != 200:
            raise fast.FetchFailed(f"{LIST_URL}: HTTP {resp.status}")
        sha = hashlib.sha256(resp.body).hexdigest()
        if sha == cursor.get("list_sha"):
            ctx.counts["list_unchanged"] += 1
            listed_leg, listed_high = int(cursor["listed"][0]), int(cursor["listed"][1])
            shown: list[int] = []
        else:
            ctx.sink(RawObject(RawRef(SOURCE, "ShowVotes"), (fast.part_of("list", resp),)))
            listed = parse_vote_list(resp.body)
            listed_leg = listed.legislature
            shown = sorted(r.rcs for r in listed.rows)
            listed_high = max(shown, default=0)
            ctx.counts["list_changed"] += 1
        legislature = int(cursor.get("legislature", listed_leg))
        high = int(cursor.get("high", 0))
        pending: dict[str, int] = {str(k): int(v) for k, v in (cursor.get("pending") or {}).items()}
        if cursor and listed_leg > legislature:
            # A new Legislature numbers from 1 again; its roll calls are all new.
            for rcs in sorted(int(k) for k in pending):
                ctx.errors.append(
                    {"ref": roll_file(rcs), "error": f"dropped at the {listed_leg}th Legislature"}
                )
            legislature, high, pending = listed_leg, 0, {}
        elif listed_leg < legislature:
            raise fast.FetchFailed(f"the vote list went back to the {listed_leg}th Legislature")
        since = datetime.fromisoformat(cursor.get("since") or now.isoformat())
        votes = _Votes(ctx, roster, legislature, kind, since)
        if not cursor:
            # The backfill: the roll calls the list shows now, silently. Older ones stay with
            # Open States, which already holds them.
            for rcs in shown:
                votes.attempt(rcs, pending)
            high = listed_high
        else:
            for rcs in sorted(int(k) for k in pending):
                votes.attempt(rcs, pending)
            last = min(listed_high, high + LIVE_BUDGET)
            for rcs in range(high + 1, last + 1):
                votes.attempt(rcs, pending)
            high = max(high, last)
        relink_if_changed(
            ctx.conn,
            SOURCE,
            OK,
            fingerprint(roster.members),
            ctx.counts,
            ctx.errors,
            lambda: relink(ctx.conn, roster),
        )
        value: dict[str, Any] = {
            "legislature": legislature,
            "high": high,
            "since": since.isoformat(),
            "pending": pending,
            "list_sha": sha,
            "listed": [listed_leg, listed_high],
            "checked_at": now.isoformat(),
        }
        save_cursor(ctx.conn, SOURCE, OK, Cursor(value))
        ctx.conn.commit()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=OK,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


class VotesProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the House's
    vote list, with its validator and last SHA-256 kept in memory. The list is the same bytes
    until a roll call is added, so a quiet poll costs a 304 (or a hash of the list, which answers
    no validators) and opens no run."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        return self.state.check(client, LIST_URL)


def run_all(conn: Any, client: Any, store: RawStore) -> RunResult | None:
    """The floor vote run, then the House's committee meetings at the same pace (K-513)."""
    first = not bool(load_cursor(conn, SOURCE, OK).value)
    result = run_live(conn, client, store)
    if result is not None:
        try:
            hearings.run_live(conn, client, store, live=not first)
        except Exception as e:  # noqa: BLE001 - the vote run is already committed
            print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
    return result


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ok_okhouse.live",
        run=run_all,
        probe=VotesProbe(),
        jurisdiction_id=OK,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
