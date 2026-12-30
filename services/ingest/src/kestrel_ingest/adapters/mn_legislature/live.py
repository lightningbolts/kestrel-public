"""The Minnesota roll call runner (decision 0097).

Run as `python -m kestrel_ingest.adapters.mn_legislature.live`.

Open States carries few Minnesota roll calls, so this runner reads them from the legislature's
own sites. It reads only the sessions whose bills core holds (the Open States loader writes
them), and writes each roll call with `commit_bill_votes`, the path the Congress runner uses
(rule 26).

* House: each pass reads the House's session list and, for each session, its vote list (one
  POST). The list gives each bill's days with a recorded vote. A bill's vote page is read when
  its days change, and once more on a later day while its last vote is from today or
  yesterday, so a roll call added on a day already listed is found within a day.
* Senate: each pass reads the journal list. A daily journal (a PDF) is read when it is new,
  and once a day while it is three days old or less, in case it is posted again. Every
  roll call in it is written; one whose names do not add up to the printed counts keeps its
  counts, gets no casts, and is reported.
* A session it has not read before is read as a backfill run: no events, no alerts (rule 5).
  The cursor keeps the time that backfill started; a roll call from on or before that day is
  history wherever it is first stored, so it never alerts. Later runs are live, and a new roll
  call records vote.recorded.
* A page that fails is retried by later passes up to `MAX_ATTEMPTS` times. A page with a roll
  call whose bill core does not hold yet is retried once a day for `MAX_NO_BILL_DAYS` days.
  Then it is reported and dropped.
* A session that has ended (its end date is past) is read on the first pass of each day only.
  The three lists are stored only when their bytes changed (decision 0368).
* Each pass links stored casts that have no person to the legislators core now holds, by the
  printed name saved on the cast.

Every page is stored raw before parsing (rule 3). Requests go through PoliteClient: robots.txt,
the rule 13 User-Agent, and one request a second per host shared across machines (decision
0079).
"""

from __future__ import annotations

import hashlib
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.mn_legislature import hearings
from kestrel_ingest.adapters.mn_legislature.parse import (
    HOUSE_LIST_URL,
    HOUSE_SUMMARY_URL,
    JOURNAL_LIST_URL,
    SOURCE,
    TZ,
    BillRef,
    Journal,
    central_today,
    fold,
    house_details_url,
    house_list_body,
    house_name,
    house_snap,
    is_bonding,
    parse_house_details,
    parse_house_list,
    parse_house_sessions,
    parse_journal,
    parse_journal_list,
    senate_snap,
)
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.congress.live import _normalizer_url, _store
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.http import PoliteClient, Response, live_user_agent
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
from kestrel_ingest.snapshot import VoteSnap

ADAPTER = "mn-legislature-votes"
MN = jurisdiction_id(BY_ABBR["mn"])
SEATS = {"mn-upper": (67, 4), "mn-lower": (134, 2)}  # seats and term years
MAX_ATTEMPTS = 12  # passes a failed page is retried before it is reported and dropped
MAX_NO_BILL_DAYS = 7  # days a page whose bill core lacks is retried, once a day
HOUSE_RECENT_DAYS = 1  # a bill voted on this recently is read again once a day
SENATE_RECENT_DAYS = 3  # a journal this recent is read again once a day


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...

    def post(self, url: str, body: bytes, content_type: str) -> Response: ...


class NoBill(Exception):
    """A roll call's bill is not in core yet."""


@dataclass(frozen=True)
class Member:
    person_id: str
    family: str  # folded
    full: str  # folded
    initial: str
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
    """Minnesota legislators in core, matched by printed name: a surname, with a first
    initial when two members share one ('Anderson, P. E.', 'Lee, F.')."""

    def __init__(self, members: list[Member]) -> None:
        self.members = members

    def by_name(self, raw: str, chamber_id: str, on: date) -> str | None:
        surname, initial = house_name(raw)
        serving = [m for m in self.members if m.serving(chamber_id, on)]
        found = [m for m in serving if m.family == surname]
        if not found:
            found = [m for m in serving if m.full.endswith(" " + surname)]
        if len({m.person_id for m in found}) > 1 and initial:
            found = [m for m in found if m.initial == initial]
        people = {m.person_id for m in found}
        return people.pop() if len(people) == 1 else None

    def people(self, names: list[str], chamber_id: str, on: date) -> dict[str, str | None]:
        """Each printed name's person. A person matched by two names on one roll call gets
        neither: one person never has two casts on one vote."""
        person = {name: self.by_name(name, chamber_id, on) for name in names}
        seen = Counter(p for p in person.values() if p)
        return {k: (p if p and seen[p] == 1 else None) for k, p in person.items()}


def _members(conn: Any) -> list[Member]:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, p.full_name, p.family_name, p.given_name, r.chamber_id,"
        " r.start_date, r.end_date from core.people p"
        " join core.person_roles r on r.person_id = p.id"
        " where r.chamber_id in ('mn-lower', 'mn-upper')"
    )
    members = []
    for pid, full, family, given, chamber, start, end in cur.fetchall():
        family = family or full.split()[-1]
        members.append(
            Member(
                pid,
                fold(family),
                fold(full),
                fold(given or full)[:1],
                chamber,
                start,
                end,
            )
        )
    conn.commit()
    return members


def _sessions(conn: Any) -> dict[str, date | None]:
    """The Minnesota sessions whose bills core holds, with their end dates, in order."""
    cur = conn.cursor()
    cur.execute(
        "select s.identifier, s.end_date from core.sessions s where s.jurisdiction_id = %s"
        " and exists (select 1 from core.bills b where b.session_id = s.id) order by 1",
        (MN,),
    )
    found = {str(r[0]): r[1] for r in cur.fetchall()}
    conn.commit()
    return found


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:16]


def _raise(failed: list[Exception]) -> None:
    """Raise one page's roll call failures together: as NoBill when every one was a missing
    bill, so the page gets the longer retry."""
    if not failed:
        return
    if len(failed) == 1:
        raise failed[0]
    text = "; ".join(f"{type(e).__name__}: {e}" for e in failed)
    raise NoBill(text) if all(isinstance(e, NoBill) for e in failed) else RuntimeError(text)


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
    retry: dict[str, dict[str, Any]]
    counts: Counter[str] = field(default_factory=Counter)
    bonds: dict[tuple[str, BillRef], bool] = field(default_factory=dict)
    errors: list[dict[str, str]] = field(default_factory=list)
    shas: dict[str, str] = field(default_factory=dict)  # list key -> sha of the bytes stored

    def _save(self, name: str, key: str, resp: Response, once: bool = False) -> int | None:
        """Store the response, then fail on a status other than 200. With `once`, a 200 whose
        bytes match the ones last stored under `key` is not stored again (rule 3 holds: they
        are stored already)."""
        self.counts["fetched"] += 1
        if once and resp.status == 200 and self.shas.get(key) == _sha(resp.body):
            self.counts["list_not_stored"] += 1
            return None
        ids = store_raw(
            self.conn, self.store, self.run_id, RawObject(RawRef(SOURCE, key), (_part(name, resp),))
        )
        if resp.status != 200:
            raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
        if once:
            self.shas[key] = _sha(resp.body)
        return ids[name]

    def get(self, name: str, key: str, url: str) -> tuple[bytes, int]:
        resp = self.client.get(url)
        raw_id = self._save(name, key, resp)
        if raw_id is None:
            raise RuntimeError(f"{url}: not stored")
        return resp.body, raw_id

    def get_list(self, name: str, key: str, url: str) -> bytes:
        return self._listed(name, key, self.client.get(url))

    def post_list(self, name: str, key: str, url: str, body: bytes) -> bytes:
        resp = self.client.post(url, body, "application/json; charset=utf-8")
        return self._listed(name, key, resp)

    def _listed(self, name: str, key: str, resp: Response) -> bytes:
        self._save(name, key, resp, once=True)
        return resp.body

    def silent(self, session: str, snap: VoteSnap) -> bool:
        """History stays silent wherever it is first stored (rule 5). Votes carry only a
        date, so one from the backfill's own day counts as history."""
        if self.kind == "backfill":
            return True
        cutoff = self.cutoffs.get(session)
        if not cutoff:
            return False
        return snap.voted_on <= datetime.fromisoformat(cutoff).astimezone(ZoneInfo(TZ)).date()

    def bonding(self, session: str, bill: BillRef) -> bool:
        """Does the bill's title in core authorize state bonds (three fifths to pass)?"""
        key = (session, bill)
        if key not in self.bonds:
            cur = self.conn.cursor()
            cur.execute(
                "select b.title from core.bills b join core.sessions s on s.id = b.session_id"
                " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
                " and b.base_number = %s",
                (MN, session, bill.bill_type, bill.number),
            )
            row = cur.fetchone()
            self.bonds[key] = is_bonding(row[0] if row else None)
        return self.bonds[key]

    def commit(self, session: str, bill: BillRef, snap: VoteSnap, raw_id: int) -> None:
        if counts_match(snap) is False:
            self.counts["counts_mismatch"] += 1
        self.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            self.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=MN,
            session_identifier=session,
            bill_type=bill.bill_type,
            base_number=bill.number,
            run_id=self.run_id,
            run_kind="backfill" if self.silent(session, snap) else self.kind,
            raw_object_id=raw_id,
        )
        if done is None:
            raise NoBill(f"{session} {bill.bill_type} {bill.number} is not in core")
        self.counts["votes_written"] += done.written
        self.counts["events"] += done.recorded

    def attempt(self, ref: str, work: Callable[[], None]) -> bool:
        """Run one page's work, catching its failure. True when it succeeded or was given up,
        so the caller marks the page read; False while it waits to be retried."""
        entry = self.retry.get(ref, {"attempts": 0})
        try:
            work()
        except Exception as e:
            self.conn.rollback()
            self.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
            no_bill = isinstance(e, NoBill)
            attempts = int(entry.get("attempts", 0)) + 1
            cap = MAX_NO_BILL_DAYS if no_bill else MAX_ATTEMPTS
            if attempts >= cap:
                self.retry.pop(ref, None)
                self.errors.append({"ref": ref, "error": f"gave up after {cap} tries"})
                return True
            self.retry[ref] = {
                "attempts": attempts,
                "no_bill": no_bill,
                "tried": self.today.isoformat(),
            }
            return False
        self.retry.pop(ref, None)
        return True

    def waiting(self, ref: str) -> bool:
        """A page on the retry list that may be tried now: a page whose bill core lacks is
        tried once a day."""
        entry = self.retry.get(ref)
        if entry is None:
            return False
        return not entry.get("no_bill") or str(entry.get("tried", "")) < self.today.isoformat()

    # --- House -----------------------------------------------------------------------------

    def house(self, session: str, key: int, state: dict[str, Any]) -> None:
        body = self.post_list("list", f"house/{session}/list", HOUSE_LIST_URL, house_list_body(key))
        read: dict[str, dict[str, Any]] = state.setdefault("house", {})
        today = self.today.isoformat()
        recent = (self.today - timedelta(days=HOUSE_RECENT_DAYS)).isoformat()
        for bill, days in sorted(parse_house_list(body).items()):
            ref = f"house/{session}/{bill}"
            listed = [d.isoformat() for d in days]
            seen = read.get(bill, {})
            due = (
                seen.get("days") != listed
                or (listed[-1] >= recent and str(seen.get("read", "")) < today)
                or self.waiting(ref)
            )
            if ref in self.retry and not self.waiting(ref):
                due = False
            if not due:
                continue
            if self.attempt(ref, partial(self.house_bill, session, key, bill)):
                read[bill] = {"days": listed, "read": today}

    def house_bill(self, session: str, key: int, bill: str) -> None:
        body, raw_id = self.get("vote", f"house/{session}/{bill}", house_details_url(key, bill))
        failed: list[Exception] = []
        for roll in parse_house_details(body):
            try:
                names = [name for name, _ in roll.casts]
                person = self.roster.people(names, "mn-lower", roll.voted_on)
                bonds = self.bonding(session, roll.bill)
                self.commit(session, roll.bill, house_snap(session, roll, person, bonds), raw_id)
            except Exception as e:  # one bad roll call must not hide the bill's others
                self.conn.rollback()
                failed.append(e)
        _raise(failed)
        self.counts["house_bills_read"] += 1

    # --- Senate ----------------------------------------------------------------------------

    def senate(self, session: str, journals: list[Journal], state: dict[str, Any]) -> None:
        read: dict[str, str] = state.setdefault("senate", {})
        today = self.today.isoformat()
        recent = self.today - timedelta(days=SENATE_RECENT_DAYS)
        for journal in journals:
            ref = f"senate/{session}/{journal.stem}"
            last = read.get(journal.stem)
            due = last is None or (journal.day >= recent and last < today)
            if ref in self.retry:
                due = self.waiting(ref)
            if due and self.attempt(ref, partial(self.journal, session, journal)):
                read[journal.stem] = today

    def journal(self, session: str, journal: Journal) -> None:
        body, raw_id = self.get("journal", f"senate/{session}/{journal.stem}", journal.url)
        failed: list[Exception] = []
        for roll in parse_journal(body):
            if roll.bill is None:
                self.counts["senate_no_bill"] += 1
                continue
            if not roll.names_match:
                self.counts["senate_names_mismatch"] += 1
                self.errors.append(
                    {
                        "ref": f"senate/{session}/{journal.stem}/{roll.number}",
                        "error": f"read {len(roll.ayes)} ayes and {len(roll.noes)} nays for"
                        f" printed {roll.yeas} and {roll.nays}: stored without casts",
                    }
                )
            try:
                names = [*roll.ayes, *roll.noes]
                person = self.roster.people(names, "mn-upper", journal.day)
                snap = senate_snap(session, journal, roll, person, self.bonding(session, roll.bill))
                self.commit(session, roll.bill, snap, raw_id)
            except Exception as e:  # one bad roll call must not hide the journal's others
                self.conn.rollback()
                failed.append(e)
        _raise(failed)
        self.counts["journals_read"] += 1


def relink(conn: Any, roster: Roster) -> int:
    """Link stored Minnesota casts that have no person, by the printed name saved on the cast,
    then fill party and district from the role (decision 0053). Fetches nothing and records no
    event. Returns the casts changed."""
    cur = conn.cursor()
    cur.execute(
        "select c.id::text, c.vote_id::text, c.source_member_id, v.chamber_id, v.voted_on"
        " from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key like %s and c.person_id is null and c.source_member_id <> ''",
        (f"{SOURCE}:%",),
    )
    found: list[tuple[str, str, str]] = []
    for cast_id, vote_id, name, chamber_id, on in cur.fetchall():
        person = roster.by_name(name, chamber_id, on)
        if person is not None:
            found.append((cast_id, vote_id, person))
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
    note: Callable[[dict[str, int]], None] | None = None,
) -> list[RunResult]:
    """One pass: a backfill run for each Minnesota session in core not read yet, then a live
    run over the sessions already read. Cursor: {"sessions": {"<session>": {"backfill": <ISO
    time>, "house": {"<bill>": {"days": [<date>], "read": <date>}}, "senate": {"<journal>":
    <date read>}}}, "retry": {"<house|senate>/<session>/<bill|journal>": {"attempts",
    "no_bill", "tried"}}, "shas": {<list key>: <sha of the bytes last stored>}}. A session past
    its end date is read on the day's first pass only (its state's "read_on"). `note` hands the
    poll probe the House session keys the run reads, so it can POST their vote lists."""
    day = today or central_today()
    cursor = load_cursor(conn, ADAPTER, MN).value
    states: dict[str, dict[str, Any]] = {
        str(k): dict(v) for k, v in dict(cursor.get("sessions", {})).items()
    }
    retry: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in cursor.get("retry", {}).items()}
    shas: dict[str, str] = {str(k): str(v) for k, v in cursor.get("shas", {}).items()}
    ends = _sessions(conn)
    sessions = list(ends)
    results: list[RunResult] = []
    if not sessions:
        return results
    _set_seats(conn)
    members = _members(conn)
    roster = Roster(members)

    def save() -> None:
        value = {"sessions": states, "retry": retry, "shas": shas}
        save_cursor(conn, ADAPTER, MN, Cursor(value))
        conn.commit()

    def make(kind: RunKind) -> _Run:
        cutoffs = {k: v.get("backfill") for k, v in states.items()}
        run_id = start_run(conn, ADAPTER, MN, kind)
        run = _Run(conn, store, client, run_id, kind, roster, day, cutoffs, retry)
        run.shas = shas
        return run

    lists: dict[str, Any] = {}

    def read_lists(run: _Run) -> None:
        """The House's session keys and the Senate's journal list, once a pass."""
        if lists:
            return
        lists["house"], lists["senate"] = {}, []
        try:
            body = run.get_list("sessions", "house/sessions", HOUSE_SUMMARY_URL)
            lists["house"] = parse_house_sessions(body)
        except Exception as e:
            conn.rollback()
            run.errors.append({"ref": "house/sessions", "error": f"{type(e).__name__}: {e}"})
        if note is not None:
            note({s: lists["house"][s] for s in sessions if s in lists["house"]})
        try:
            body = run.get_list("list", "senate/journals", JOURNAL_LIST_URL)
            lists["senate"] = parse_journal_list(body)
        except Exception as e:
            conn.rollback()
            run.errors.append({"ref": "senate/journals", "error": f"{type(e).__name__}: {e}"})

    def read(run: _Run, session: str, state: dict[str, Any]) -> None:
        read_lists(run)
        key = lists["house"].get(session)
        if key is None:
            run.counts["house_session_not_listed"] += 1
        else:
            ref = f"house/{session}/list"
            run.attempt(ref, lambda: run.house(session, key, state))
        journals = [j for j in lists["senate"] if j.session == session]
        if not journals:
            run.counts["senate_session_not_listed"] += 1
        run.senate(session, journals, state)
        state["read_on"] = day.isoformat()

    fresh: set[str] = set()
    for session in [s for s in sessions if s not in states]:
        state: dict[str, Any] = {"backfill": datetime.now(UTC).isoformat()}
        run = make("backfill")
        try:
            read(run, session, state)
        except BaseException as e:
            conn.rollback()  # the failed statement aborted the transaction
            errors = [{"ref": session, "error": repr(e)}]
            finish_run(conn, run.run_id, "failed", dict(run.counts), errors)
            save()
            raise
        states[session] = state
        fresh.add(session)
        save()
        results.append(_finish(conn, run))

    run = make("live")
    try:
        for session in sessions:
            if session in fresh:
                continue
            ended = ends[session]
            if ended is not None and ended < day and states[session].get("read_on") == str(day):
                run.counts["ended_session_read_today"] += 1
                continue
            read(run, session, states[session])
        relink_if_changed(
            conn,
            ADAPTER,
            MN,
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
        land = central_today()
        results.append(
            fast.run_cycle(
                conn,
                client,
                store,
                source=f"{SOURCE}-hearings",
                jurisdiction_id=MN,
                kind="live",
                now=now,
                today=land,
                session=fast.in_session(conn, MN, land),
                work=lambda ctx: hearings.step(ctx, live=True),
            )
        )
    return results


class ListsProbe:
    """The cheap check of poll mode (K-762, decision 0726): the House's session list and the
    Senate's journal list by conditional GET, and the House's per-session vote-list POST (the
    list `house_list_body` asks for), compared by SHA-256. That POST is the House's change
    source: the summary page only lists sessions, so watching it alone leaves new House roll
    calls to the 5-minute sweep. The session keys come from the run's `note`. A new journal on
    the Senate list, a changed session key, or a different vote list is a change."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()
        self.house: dict[str, int] = {}
        self.shas: dict[str, str] = {}

    def note(self, house: dict[str, int]) -> None:
        self.house = dict(house)
        # Forget sessions the run no longer reads, so a stale one cannot report a change.
        self.shas = {s: d for s, d in self.shas.items() if s in self.house}

    def __call__(self, client: Any) -> bool:
        changed = self.state.changed(client, [HOUSE_SUMMARY_URL, JOURNAL_LIST_URL])
        for session, key in sorted(self.house.items()):
            resp = client.post(
                HOUSE_LIST_URL, house_list_body(key), "application/json; charset=utf-8"
            )
            if resp.status != 200:
                raise fast.FetchFailed(f"{HOUSE_LIST_URL} ({session}): HTTP {resp.status}")
            sha = hashlib.sha256(resp.body).hexdigest()
            if session in self.shas and self.shas[session] != sha:
                changed = True
            self.shas[session] = sha
        return changed


def main(argv: list[str]) -> int:
    options = fast.probe_args(argv)
    if argv and options is None:
        print(
            "usage: python -m kestrel_ingest.adapters.mn_legislature.live [--hours H [--every S]]",
            file=sys.stderr,
        )
        return 2
    if options is not None:
        from kestrel_ingest.lease import LeasedConnection

        hours, every = options
        conn = LeasedConnection(lambda: connect(_normalizer_url()))
        stopping, restore = fast.stop_on_sigterm()
        probe = ListsProbe()
        try:
            counts = fast.serve(
                conn,
                PoliteClient(live_user_agent()),
                _store(),
                source=ADAPTER,
                jurisdiction_id=MN,
                run=lambda c, f, s: run_votes(c, f, s, with_hearings=True, note=probe.note),
                probe=probe,
                seconds=hours * 3600,
                every=every,
                timezone=TZ,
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
        results = run_votes(conn, PoliteClient(live_user_agent()), _store(), with_hearings=True)
    finally:
        conn.close()
    for result in results:
        print(f"run {result.run_id} {ADAPTER}: {result.status} {dict(result.counts)}")
        for error in result.errors[:50]:
            print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
