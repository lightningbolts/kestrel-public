"""The Massachusetts roll call runner (decision 0095).

Run as `python -m kestrel_ingest.adapters.ma_malegislature.live`.

Open States carries few Massachusetts roll calls, so this runner reads them from the General
Court's own site. It reads only the General Courts whose bills core holds (the Open States
loader writes them), and writes each roll call with `commit_bill_votes`, the path the Congress
runner uses (rule 26).

* House roll calls are numbered PDFs. Each pass reads from the first number it has not read,
  until `LOOKAHEAD` numbers in a row are missing.
* Senate roll calls come from the API's list. Each one takes three pages: the API's casts by
  member code, the PDF for the bill, and the bill's roll call page for the date and status.
* A General Court it has not read before is read as a backfill run: no events, no alerts
  (rule 5). The cursor keeps the time that backfill started; a roll call taken before it is
  history wherever it is first stored, so it never alerts. Later runs are live, and a new roll
  call records vote.recorded.
* A roll call that fails is retried by later runs until `MAX_ATTEMPTS`; one whose bill core does
  not hold yet, until `MAX_NO_BILL`. One that names no bill (a Senate President's election) is
  skipped for good.
* A past General Court (not the latest) is scanned once a day, and not at all once its session
  ended more than `PAST_GRACE` ago; its failed roll calls are still retried every run. A House
  number that is not there (404) is not stored, and the Speaker's page and the Senate list are
  stored only when their bytes changed (decision 0368).
* Each pass links stored casts that have no person to the legislators core now holds, by the
  member code (Senate) or the printed name (House) saved on the cast.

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
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ma_malegislature.parse import (
    LEADERSHIP_URL,
    SOURCE,
    SPEAKER,
    TZ,
    BillRef,
    BillRollCall,
    bill_roll_calls_url,
    court_number,
    fold,
    house_name,
    house_pdf_url,
    house_snap,
    member_code_of,
    parse_bill_roll_calls,
    parse_house,
    parse_senate_detail,
    parse_senate_list,
    parse_senate_pdf,
    senate_detail_url,
    senate_list_url,
    senate_pdf_url,
    senate_snap,
    source_key,
    speaker_code,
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
from kestrel_ingest.snapshot import VoteSnap

ADAPTER = "ma-malegislature-votes"
MA = jurisdiction_id(BY_ABBR["ma"])
LOOKAHEAD = 3  # missing House numbers in a row that end a scan
MAX_ATTEMPTS = 12  # runs a failed roll call is retried before it is reported and dropped
MAX_NO_BILL = 84  # a week of runs for a roll call whose bill the Open States load lacks
PAST_GRACE = timedelta(days=90)  # a past court's site is scanned this long after it ended


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


class NoBill(Exception):
    """The roll call's bill is not in core yet."""


@dataclass(frozen=True)
class Member:
    person_id: str
    code: str | None
    name: str
    family: str  # folded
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
    """Massachusetts legislators in core, matched by member code or by printed name."""

    def __init__(self, members: list[Member], speaker: str | None) -> None:
        self.members = members
        self.speaker = speaker  # the current Speaker's member code, for 'Mr. Speaker'

    def by_code(self, code: str | None, chamber_id: str, on: date) -> str | None:
        found = {
            m.person_id
            for m in self.members
            if code and m.code == code.upper() and m.serving(chamber_id, on)
        }
        return found.pop() if len(found) == 1 else None

    def by_name(self, raw: str, on: date, current: bool) -> str | None:
        if raw.strip(" *-") == SPEAKER:
            return self.by_code(self.speaker, "ma-lower", on) if current else None
        surname, initial = house_name(raw)
        found = {m for m in self.members if m.serving("ma-lower", on) and m.family == surname}
        if len(found) > 1 and initial:
            found = {m for m in found if m.initial == initial}
        people = {m.person_id for m in found}
        return people.pop() if len(people) == 1 else None

    def name(self, code: str, on: date) -> str:
        for m in self.members:
            if m.code == code.upper() and m.serving("ma-upper", on):
                return m.name
        return code


def _members(conn: Any) -> list[Member]:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, p.full_name, p.family_name, p.given_name, r.chamber_id,"
        " r.start_date, r.end_date, (select string_agg(l ->> 'url', ' ')"
        " from jsonb_array_elements(p.links) l) from core.people p"
        " join core.person_roles r on r.person_id = p.id"
        " where r.chamber_id in ('ma-lower', 'ma-upper')"
    )
    members = []
    for pid, full, family, given, chamber, start, end, urls in cur.fetchall():
        code = None
        for url in (urls or "").split():
            code = code or member_code_of(url)
        family = family or full.split()[-1]
        members.append(
            Member(pid, code, full, fold(family), fold(given or full)[:1], chamber, start, end)
        )
    conn.commit()
    return members


def _courts(conn: Any) -> dict[int, str]:
    """The General Courts whose bills core holds, by number, with their session identifier."""
    return {n: ident for n, (ident, _) in _court_ends(conn).items()}


def _court_ends(conn: Any) -> dict[int, tuple[str, date | None]]:
    """The General Courts whose bills core holds, by number, with their session identifier and
    end date."""
    cur = conn.cursor()
    cur.execute(
        "select s.identifier, s.end_date from core.sessions s where s.jurisdiction_id = %s"
        " and exists (select 1 from core.bills b where b.session_id = s.id)",
        (MA,),
    )
    courts = {n: (str(r[0]), r[1]) for r in cur.fetchall() if (n := court_number(str(r[0])))}
    conn.commit()
    return courts


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:16]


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
    current: int  # the latest General Court
    sessions: dict[int, str]
    cutoffs: dict[str, str | None]  # court -> when its backfill started
    retry: dict[str, dict[str, Any]]
    skip: set[str]
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)
    bill_pages: dict[tuple[int, str], list[BillRollCall]] = field(default_factory=dict)
    shas: dict[str, str] = field(default_factory=dict)  # url -> sha of the bytes last stored
    have: dict[int, set[str]] = field(default_factory=dict)  # court -> stored vote source keys

    def get(
        self, name: str, key: str, url: str, *, missing_ok: bool = False, once: bool = False
    ) -> tuple[Response, int | None]:
        """Fetch and store one page. A 404 with `missing_ok` (a House number not taken yet) is
        not stored; with `once`, bytes equal to the ones last stored under this URL are not
        stored again (they are stored already, rule 3)."""
        resp = self.client.get(url)
        self.counts["fetched"] += 1
        if missing_ok and resp.status == 404:
            self.counts["not_there"] += 1
            return resp, None
        if once and resp.status == 200:
            if self.shas.get(url) == _sha(resp.body):
                self.counts["unchanged_not_stored"] += 1
                return resp, None
        ids = store_raw(
            self.conn, self.store, self.run_id, RawObject(RawRef(SOURCE, key), (_part(name, resp),))
        )
        if once and resp.status == 200:
            self.shas[url] = _sha(resp.body)
        return resp, ids[name]

    def ok(self, name: str, key: str, url: str, *, once: bool = False) -> tuple[bytes, int | None]:
        resp, raw_id = self.get(name, key, url, once=once)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        return resp.body, raw_id

    def raw(self, name: str, key: str, url: str) -> tuple[bytes, int]:
        body, raw_id = self.ok(name, key, url)
        if raw_id is None:  # only `once` skips the store
            raise RuntimeError(f"{url}: not stored")
        return body, raw_id

    def load_speaker(self) -> None:
        """The Speaker's member code, for the House's 'Mr. Speaker'. Without it, that cast is
        stored unlinked and a later pass links it."""
        try:
            resp, _ = self.get("leadership", "leadership/House", LEADERSHIP_URL, once=True)
        except Exception as e:
            self.conn.rollback()
            self.errors.append({"ref": "leadership", "error": f"{type(e).__name__}: {e}"})
            return
        self.roster.speaker = speaker_code(resp.body) if resp.status == 200 else None

    def stored(self, court: int, key: str) -> bool:
        """Whether core holds the roll call, from one query per court a run."""
        if court not in self.have:
            cur = self.conn.cursor()
            cur.execute(
                "select source_key from core.votes where source_key like %s",
                (f"{SOURCE}:{court}:%",),
            )
            self.have[court] = {str(r[0]) for r in cur.fetchall()}
            self.conn.commit()
        return key in self.have[court]

    def silent(self, court: int, snap: VoteSnap) -> bool:
        """History stays silent wherever it is first stored (rule 5)."""
        if self.kind == "backfill":
            return True
        cutoff = self.cutoffs.get(str(court))
        if not cutoff:
            return False
        started = datetime.fromisoformat(cutoff)
        if snap.voted_at is not None:
            return snap.voted_at < started
        return snap.voted_on <= started.astimezone(ZoneInfo(TZ)).date()

    def commit(self, court: int, bill: BillRef, snap: VoteSnap, raw_id: int) -> None:
        if counts_match(snap) is False:
            self.counts["counts_mismatch"] += 1
        self.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            self.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=MA,
            session_identifier=self.sessions[court],
            bill_type=bill.bill_type,
            base_number=bill.number,
            run_id=self.run_id,
            run_kind="backfill" if self.silent(court, snap) else self.kind,
            raw_object_id=raw_id,
        )
        if done is None:
            raise NoBill(f"{self.sessions[court]} {bill.key} is not in core")
        self.counts["votes_written"] += done.written
        self.counts["events"] += done.recorded

    def house(self, court: int, n: int) -> bool:
        """Read House roll call n. False when the site has no such roll call."""
        resp, raw_id = self.get(
            "vote", f"{court}/House/{n}", house_pdf_url(court, n), missing_ok=True
        )
        if resp.status == 404:
            return False
        if resp.status != 200 or raw_id is None:
            raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
        roll = parse_house(resp.body)
        if roll.bill is None:
            self.skip.add(source_key(court, "House", n))
            self.counts["no_bill"] += 1
            return True
        day = roll.voted_at.date()
        person = _unique(
            {name: self.roster.by_name(name, day, court == self.current) for name, _ in roll.casts}
        )
        self.commit(court, roll.bill, house_snap(court, roll, person), raw_id)
        return True

    def listed(self, court: int, bill: BillRef) -> list[BillRollCall]:
        if (court, bill.key) not in self.bill_pages:
            body, _ = self.ok("bill", f"{court}/{bill.key}", bill_roll_calls_url(court, bill.key))
            self.bill_pages[(court, bill.key)] = parse_bill_roll_calls(body)
        return self.bill_pages[(court, bill.key)]

    def senate(self, court: int, n: int) -> None:
        key = f"{court}/Senate/{n}"
        body, raw_id = self.raw("vote", key, senate_detail_url(court, n))
        casts = parse_senate_detail(body)
        pdf_body, _ = self.ok("pdf", key + "/pdf", senate_pdf_url(court, n))
        pdf = parse_senate_pdf(pdf_body)
        if pdf.bill is None:
            self.skip.add(source_key(court, "Senate", n))
            self.counts["no_bill"] += 1
            return
        entry = [r for r in self.listed(court, pdf.bill) if r.chamber == "Senate" and r.number == n]
        if not entry:
            raise RuntimeError(f"{pdf.bill.key} lists no Senate roll call {n} yet")
        day = entry[0].voted_on
        names = {code: self.roster.name(code, day) for code, _ in casts.casts}
        person = _unique(
            {code: self.roster.by_code(code, "ma-upper", day) for code, _ in casts.casts}
        )
        snap = senate_snap(court, pdf, casts, entry[0], names, person)
        self.commit(court, pdf.bill, snap, raw_id)

    def attempt(self, court: int, chamber: str, n: int) -> bool:
        """Read one roll call, catching its failure. False when the House has no such number, or
        when the fetch failed: a run of failures (a 503 outage) then ends the scan like a run of
        missing numbers, and the failed numbers wait in the retry list for the next run."""
        ref = f"{court}/{chamber}/{n}"
        try:
            if chamber == "House":
                found = self.house(court, n)
            else:
                self.senate(court, n)
                found = True
        except Exception as e:
            self.conn.rollback()
            entry = self.retry.get(ref, {"attempts": 0})
            attempts = int(entry["attempts"]) + 1
            cap = MAX_NO_BILL if isinstance(e, NoBill) else MAX_ATTEMPTS
            self.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
            if attempts >= cap:
                self.retry.pop(ref, None)
                self.skip.add(source_key(court, chamber, n))
                self.errors.append({"ref": ref, "error": f"gave up after {cap} runs"})
            else:
                self.retry[ref] = {"attempts": attempts}
            return isinstance(e, NoBill)  # the roll call exists; its bill is not stored yet
        self.retry.pop(ref, None)
        return found

    def court(self, court: int, state: dict[str, Any], *, scan: bool = True) -> None:
        """Retry the court's failed roll calls, then, with `scan`, read its new ones."""
        retried = sorted(r for r in list(self.retry) if r.startswith(f"{court}/"))

        def waiting(chamber: str, n: int) -> bool:
            """Not stored, not skipped, and not just retried."""
            key = source_key(court, chamber, n)
            ref = f"{court}/{chamber}/{n}"
            return ref not in retried and key not in self.skip and not self.stored(court, key)

        # A retried House number found this run moves the scan on; one that failed again or
        # is still missing (a 404 after an outage) counts as a miss, so the scan stops short
        # of it and reads it on a later run.
        outcome: dict[int, bool] = {}
        for ref in retried:
            _, chamber, number = ref.split("/")
            found = self.attempt(court, chamber, int(number))
            if chamber == "House":
                outcome[int(number)] = found
        if not scan:
            return
        n, misses = int(state.get("house_next", 1)), 0
        while misses < LOOKAHEAD:
            at = n + misses
            if at in outcome:
                found = outcome[at]
            elif not waiting("House", at):
                found = True  # stored or skipped
            else:
                found = self.attempt(court, "House", at)
            if found:
                n, misses = at + 1, 0
            else:
                misses += 1
        state["house_next"] = n
        body, _ = self.ok("list", f"{court}/Senate", senate_list_url(court), once=True)
        for rc in parse_senate_list(body):
            if waiting("Senate", rc):
                self.attempt(court, "Senate", rc)


def relink(conn: Any, roster: Roster, current: int) -> int:
    """Link stored Massachusetts casts that have no person, by the member code (Senate) or the
    printed name (House) saved on the cast, then fill party and district from the role
    (decision 0053). Fetches nothing and records no event. Returns the casts changed."""
    cur = conn.cursor()
    cur.execute(
        "select c.id::text, c.vote_id::text, v.source_key, c.source_member_id, v.chamber_id,"
        " v.voted_on from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key like %s and c.person_id is null and c.source_member_id <> ''",
        (f"{SOURCE}:%",),
    )
    found: list[tuple[str, str, str]] = []
    for cast_id, vote_id, key, member, chamber_id, on in cur.fetchall():
        court = int(key.split(":")[1])
        if chamber_id == "ma-upper":
            person = roster.by_code(member, chamber_id, on)
        else:
            person = roster.by_name(member, on, court == current)
        if person is not None:
            found.append((cast_id, vote_id, person))
    twice = Counter((vote, person) for _, vote, person in found)
    changed = link_casts_to(cur, [(c, p) for c, v, p in found if twice[(v, p)] == 1])
    conn.commit()
    return changed


def run_votes(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    now: datetime | None = None,
    note: Callable[[dict[int, int]], None] | None = None,
) -> list[RunResult]:
    """One pass: a backfill run for each General Court in core not read yet, then a live run
    over the courts already read: the latest court every run, a past one once a day until
    `PAST_GRACE` after it ended. Cursor: {"courts": {"<court>": {"backfill": <ISO time>,
    "house_next": <n>, "scanned": <local date>}}, "retry": {"<court>/<chamber>/<n>":
    {"attempts"}}, "skip": [<source key>, ...], "shas": {<url>: <sha of the bytes last
    stored>}}."""
    today = (now or datetime.now(UTC)).astimezone(ZoneInfo(TZ)).date()
    cursor = load_cursor(conn, ADAPTER, MA).value
    courts_state: dict[str, dict[str, Any]] = {
        str(k): dict(v) for k, v in dict(cursor.get("courts", {})).items()
    }
    retry: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in cursor.get("retry", {}).items()}
    skip: set[str] = set(cursor.get("skip", []))
    shas: dict[str, str] = {str(k): str(v) for k, v in cursor.get("shas", {}).items()}

    def noted() -> None:
        """Tell the probe each court's next House number, so it watches the one PDF the run will
        read next (a HEAD, not the PDF's bytes)."""
        if note is not None:
            note({int(k): int(v.get("house_next", 1)) for k, v in courts_state.items()})

    noted()
    found = _court_ends(conn)
    sessions = {n: ident for n, (ident, _) in found.items()}
    results: list[RunResult] = []
    if not sessions:
        return results
    current = max(sessions)
    members = _members(conn)
    roster = Roster(members, None)
    speaker_loaded: list[bool] = []

    def save() -> None:
        value = {"courts": courts_state, "retry": retry, "skip": sorted(skip), "shas": shas}
        save_cursor(conn, ADAPTER, MA, Cursor(value))
        conn.commit()

    def make(kind: RunKind, cutoffs: dict[str, str | None]) -> _Run:
        run_id = start_run(conn, ADAPTER, MA, kind)
        run = _Run(
            conn, store, client, run_id, kind, roster, current, sessions, cutoffs, retry, skip
        )
        run.shas = shas
        if not speaker_loaded:
            run.load_speaker()
            speaker_loaded.append(True)
        return run

    def cutoffs() -> dict[str, str | None]:
        return {k: v.get("backfill") for k, v in courts_state.items()}

    fresh: set[int] = set()
    for court in sorted(c for c in sessions if str(c) not in courts_state):
        state: dict[str, Any] = {
            "backfill": datetime.now(UTC).isoformat(),
            "scanned": today.isoformat(),
        }
        run = make("backfill", cutoffs())
        try:
            run.court(court, state)
        except BaseException as e:
            conn.rollback()  # the failed statement aborted the transaction
            errors = [{"ref": str(court), "error": repr(e)}]
            finish_run(conn, run.run_id, "failed", dict(run.counts), errors)
            save()
            raise
        courts_state[str(court)] = state
        fresh.add(court)
        save()
        results.append(_finish(conn, run))

    run = make("live", cutoffs())
    try:
        for court in sorted(c for c in sessions if c not in fresh):
            state = courts_state[str(court)]
            scan = court == current or _scan_past(found[court][1], state, today)
            if not scan:
                run.counts["past_court_not_scanned"] += 1
            run.court(court, state, scan=scan)
            if scan:
                state["scanned"] = today.isoformat()
        relink_if_changed(
            conn,
            ADAPTER,
            MA,
            fingerprint([*members, current, roster.speaker]),
            run.counts,
            run.errors,
            lambda: relink(conn, roster, current),
        )
    except BaseException as e:
        conn.rollback()  # the failed statement aborted the transaction
        finish_run(conn, run.run_id, "failed", dict(run.counts), [{"ref": "", "error": repr(e)}])
        save()
        raise
    save()
    results.append(_finish(conn, run))
    noted()
    return results


def _scan_past(ended: date | None, state: dict[str, Any], today: date) -> bool:
    """A past court's roll calls are complete soon after it ends: its site is scanned once a
    day, and not at all after `PAST_GRACE`. Its failed roll calls are retried either way."""
    if ended is not None and today - ended > PAST_GRACE:
        return False
    return state.get("scanned") != today.isoformat()


def _finish(conn: Any, run: _Run) -> RunResult:
    status = "partial" if run.errors else "succeeded"
    finish_run(conn, run.run_id, status, dict(run.counts), run.errors)
    return RunResult(run.run_id, status, run.counts, run.errors)


class VotesProbe:
    """The cheap check of poll mode (K-762, decision 0726): each court's Senate roll call list,
    compared by its roll call numbers (not the list's bytes), and a HEAD of the next House roll
    call PDF the run will read (the number after the newest stored). A 404 is the missing state;
    the first sight is the baseline, and a number that appears is a change. The run tells the
    probe each court's next House number (`note`)."""

    def __init__(self) -> None:
        self.courts: dict[int, int] = {}
        self.state = fast.SourceProbe()
        self.house_seen: dict[int, tuple[int, bool]] = {}

    def note(self, courts: dict[int, int]) -> None:
        self.courts = {int(k): int(v) for k, v in courts.items()}
        for court in list(self.house_seen):
            if court not in self.courts:
                self.house_seen.pop(court, None)

    def __call__(self, client: Any) -> bool:
        changed = False
        for court in sorted(self.courts):
            if self.state.check(
                client,
                senate_list_url(court),
                digest=lambda body: tuple(parse_senate_list(body)),
            ):
                changed = True
            number = self.courts[court]
            held = self.house_seen.get(court)
            if held is not None and held[0] != number:
                held = None  # the run read the last number: the next one starts afresh
            resp = client.head(house_pdf_url(court, number))
            found = resp.status == 200
            if resp.status not in (200, 404, 410):
                raise fast.FetchFailed(f"{house_pdf_url(court, number)}: HTTP {resp.status}")
            self.house_seen[court] = (number, found)
            if held is not None and not held[1] and found:
                changed = True  # it was missing at the baseline and is posted now
        return changed


def main(argv: list[str]) -> int:
    options = fast.probe_args(argv)
    if argv and options is None:
        print(
            "usage: python -m kestrel_ingest.adapters.ma_malegislature.live"
            " [--hours H [--every S]]",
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
                jurisdiction_id=MA,
                run=lambda c, cl, s: run_votes(c, cl, s, note=probe.note),
                probe=probe,
                seconds=hours * 3600,
                every=every,
                timezone=TZ,
                idle=3600.0,  # the old hourly vote cron, between sessions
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
        results = run_votes(conn, PoliteClient(agent), _store())
    finally:
        conn.close()
    for result in results:
        print(f"run {result.run_id} {ADAPTER}: {result.status} {dict(result.counts)}")
        for error in result.errors[:50]:
            print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
