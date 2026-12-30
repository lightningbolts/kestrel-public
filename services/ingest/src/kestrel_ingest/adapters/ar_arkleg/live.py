"""The Arkansas roll call runner (decision 0094).

Run as `python -m kestrel_ingest.adapters.ar_arkleg.live`.

Open States stopped carrying Arkansas votes in April 2023, so this runner reads them from the
legislature's own site. Bills come from core (the Open States loader writes them); for each
one it reads the bill page, then every roll call the page links to that core does not hold
yet, and writes it with `commit_bill_votes`, the path the Congress runner uses (rule 26).

* A session it has not read before is read in full as a backfill run: no events, no alerts
  (rule 5). The cursor then lists the session as done, with the time its backfill started.
* After that, each run is live: it reads the bills of done sessions with an action in the last
  `RECENT_DAYS` days, and a new roll call records vote.recorded. A roll call taken before its
  session's backfill started is history wherever it is first stored, so it never alerts.
* A roll call that fails does not stop the bill's other roll calls. The bill goes to the
  cursor's retry list, read first by later runs, until `MAX_ATTEMPTS`; its stored roll calls
  are not fetched again.
* Each pass links stored casts that have no person to the legislators core now holds, by the
  member key saved on the cast, without fetching the roll call again or recording an event.
* The two chambers' seat counts are set when missing, so elected-member thresholds have a
  number (Ark. Const. art. 5, secs. 2 and 3: 35 senators, 100 representatives).

A bill page whose print (`page_print`: its bytes without the form token) matches the one last
stored for that bill is parsed without being stored again: it is stored already (rule 3,
decision 0368).

Every page is stored raw before parsing (rule 3). Requests go through PoliteClient: robots.txt,
the rule 13 User-Agent, and one request a second per host shared across machines (decision
0079). Settings come from the environment, as for the Congress runner.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

from kestrel_ingest.adapters.ar_arkleg import hearings
from kestrel_ingest.adapters.ar_arkleg.parse import (
    SOURCE,
    VoteLink,
    bill_url,
    central_today,
    member_key_of,
    page_print,
    parse_bill_page,
    parse_roll_call,
    session_code,
    vote_snap,
)
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.congress.live import _normalizer_url, _store
from kestrel_ingest.db import connect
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

ADAPTER = "ar-arkleg-votes"
AR = jurisdiction_id(BY_ABBR["ar"])
SEATS = {"ar-upper": (35, 4), "ar-lower": (100, 2)}  # seats and term years
RECENT_DAYS = 7  # a live run reads bills with an action this recent
MAX_ATTEMPTS = 6  # runs a failed bill is retried before it is reported and dropped


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


@dataclass(frozen=True)
class Bill:
    session: str  # the Open States session identifier: '2025', '2024F'
    bill_type: str
    base_number: int
    last_action_on: date | None

    @property
    def key(self) -> str:  # the site's bill id, 'HB1001'
        return f"{self.bill_type}{self.base_number}"


def _bills(conn: Any) -> list[Bill]:
    cur = conn.cursor()
    cur.execute(
        "select s.identifier, b.bill_type, b.base_number, b.last_action_on from core.bills b"
        " join core.sessions s on s.id = b.session_id where b.jurisdiction_id = %s"
        " and b.removed_at is null order by s.identifier, b.bill_type, b.base_number",
        (AR,),
    )
    bills = [Bill(r[0], r[1], int(r[2]), r[3]) for r in cur.fetchall()]
    conn.commit()
    return bills


@dataclass(frozen=True)
class Seat:
    person_id: str
    chamber_id: str
    start: date
    end: date | None


def _seats(conn: Any) -> dict[str, list[Seat]]:
    """Arkansas legislators by member key, from the arkleg links openstates/people lists."""
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, l ->> 'url', r.chamber_id, r.start_date, r.end_date"
        " from core.people p cross join lateral jsonb_array_elements(p.links) l"
        " join core.person_roles r on r.person_id = p.id"
        " where r.chamber_id in ('ar-upper', 'ar-lower') and l ->> 'url' ilike '%%member=%%'"
    )
    seats: dict[str, list[Seat]] = {}
    for pid, url, chamber, start, end in cur.fetchall():
        key = member_key_of(url)
        if key:
            seat = Seat(pid, chamber, start, end)
            if seat not in seats.setdefault(key, []):
                seats[key].append(seat)
    conn.commit()
    return seats


def person_for(
    seats: Mapping[str, list[Seat]], key: str | None, chamber_id: str, on: date
) -> str | None:
    """The one person with this member key serving in the chamber on the day, or None."""
    found = {
        s.person_id
        for s in seats.get(key or "", [])
        if s.chamber_id == chamber_id and s.start <= on and (s.end is None or on < s.end)
    }
    return found.pop() if len(found) == 1 else None


def _part(name: str, resp: Response) -> RawPart:
    return RawPart(name, resp.url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


@dataclass
class _Run:
    conn: Any
    store: RawStore
    client: Fetcher
    run_id: int
    kind: RunKind
    seats: Mapping[str, list[Seat]]
    retry: dict[str, dict[str, Any]]
    cutoffs: Mapping[str, datetime | None]  # session -> when its backfill started
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)
    pages: dict[str, str] = field(default_factory=dict)  # bill ref -> print of the page stored

    def get(self, name: str, key: str, url: str) -> tuple[Response, int]:
        resp = self.client.get(url)
        ids = store_raw(
            self.conn, self.store, self.run_id, RawObject(RawRef(SOURCE, key), (_part(name, resp),))
        )
        self.counts["fetched"] += 1
        return resp, ids[name]

    def _stored(self, source_key: str) -> bool:
        cur = self.conn.cursor()
        cur.execute("select 1 from core.votes where source_key = %s", (source_key,))
        found = cur.fetchone() is not None
        self.conn.commit()
        return found

    def bill(self, bill: Bill, kind: RunKind) -> None:
        """Read one bill page and the roll calls it links to that core does not hold."""
        code = session_code(bill.session)
        ref = f"{bill.session}/{bill.key}"
        entry = self.retry.pop(ref, None) or {
            "session": bill.session,
            "bill_type": bill.bill_type,
            "base_number": bill.base_number,
            "attempts": 0,
        }
        try:
            resp = self.client.get(bill_url(bill.key, code))
            self.counts["fetched"] += 1
            printed = page_print(resp.body) if resp.status == 200 else None
            if printed is not None and self.pages.get(ref) == printed:
                self.counts["pages_not_stored"] += 1
            else:
                store_raw(
                    self.conn,
                    self.store,
                    self.run_id,
                    RawObject(RawRef(SOURCE, ref), (_part("bill", resp),)),
                )
            if resp.status != 200:
                raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
            links = parse_bill_page(resp.body)
            if printed is not None:
                self.pages[ref] = printed
        except Exception as e:
            self.conn.rollback()
            self._failed(ref, entry, f"{type(e).__name__}: {e}")
            return
        failed: list[str] = []
        for link in links:  # one bad roll call must not hide the bill's others
            try:
                self.vote(bill, code, link, kind)
            except Exception as e:
                self.conn.rollback()
                failed.append(f"{link.chamber} {link.rcs}: {type(e).__name__}: {e}")
        if failed:
            self._failed(ref, entry, "; ".join(failed))
        else:
            self.counts["bills_read"] += 1

    def vote(self, bill: Bill, code: str, link: VoteLink, kind: RunKind) -> None:
        source_key = f"{SOURCE}:{code}:{link.chamber}:{link.rcs}:{bill.key}"
        if self._stored(source_key):
            self.counts["votes_already_stored"] += 1
            return
        resp, raw_id = self.get("vote", f"{code}/{link.chamber}/{link.rcs}", link.url)
        if resp.status != 200:
            raise RuntimeError(f"{link.url}: HTTP {resp.status}")
        roll = parse_roll_call(resp.body)
        chamber_id = f"ar-{'lower' if link.chamber == 'House' else 'upper'}"
        day = roll.voted_at.date()
        people = {key: person_for(self.seats, key, chamber_id, day) for _, key, _ in roll.casts}
        snap = vote_snap(link, roll, code, bill.key, people)
        # History is silent wherever it is first stored (rule 5): a backfill run, or a roll
        # call taken before its session's backfill started that a retry or live run recovers.
        cutoff = self.cutoffs.get(bill.session)
        if cutoff is not None and roll.voted_at < cutoff:
            kind = "backfill"
        if counts_match(snap) is False:
            self.counts["counts_mismatch"] += 1
        self.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            self.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=AR,
            session_identifier=bill.session,
            bill_type=bill.bill_type,
            base_number=bill.base_number,
            run_id=self.run_id,
            run_kind=kind,
            raw_object_id=raw_id,
        )
        if done is None:
            raise RuntimeError(f"{bill.session} {bill.key} is not in core")
        self.counts["votes_written"] += done.written
        self.counts["events"] += done.recorded

    def _failed(self, ref: str, entry: dict[str, Any], error: str) -> None:
        self.errors.append({"ref": ref, "error": error})
        attempts = int(entry.get("attempts", 0)) + 1
        if attempts >= MAX_ATTEMPTS:
            self.errors.append({"ref": ref, "error": f"gave up after {MAX_ATTEMPTS} runs"})
        else:
            self.retry[ref] = {**entry, "attempts": attempts}

    def retry_waiting(self, refs: set[str]) -> None:
        """Read again the bills that failed in an earlier pass (not ones this pass just tried)."""
        for ref in sorted(refs & set(self.retry)):
            entry = self.retry[ref]
            bill = Bill(
                str(entry["session"]), str(entry["bill_type"]), int(entry["base_number"]), None
            )
            self.bill(bill, self.kind)


def relink(conn: Any, seats: Mapping[str, list[Seat]]) -> int:
    """Link stored Arkansas casts that have no person, by the member key saved on the cast, the
    chamber, and the vote date, then fill party and district from the role (decision 0053).
    Fetches nothing and records no event. Returns the casts changed."""
    cur = conn.cursor()
    cur.execute(
        "select c.id::text, c.source_member_id, v.chamber_id, v.voted_on"
        " from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key like %s and c.person_id is null and c.source_member_id <> ''",
        (f"{SOURCE}:%",),
    )
    found = [
        (cast_id, person)
        for cast_id, key, chamber_id, on in cur.fetchall()
        if (person := person_for(seats, key, chamber_id, on)) is not None
    ]
    changed = link_casts_to(cur, found)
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
    conn: Any, client: Fetcher, store: RawStore, *, today: date | None = None
) -> list[RunResult]:
    """One pass: a backfill run for each Arkansas session in core not read yet, then a live run
    over recent bills of the sessions already read. Cursor: {"done": {<session>: <ISO time its
    backfill started>}, "retry": {"<session>/<bill>": {"session", "bill_type", "base_number",
    "attempts"}}, "pages": {"<session>/<bill>": <print of the bill page last stored>}}."""
    day = today or central_today()
    cursor = load_cursor(conn, ADAPTER, AR).value
    cutoffs: dict[str, datetime | None] = {
        str(k): datetime.fromisoformat(v) if v else None
        for k, v in dict(cursor.get("done", {})).items()
    }
    retry: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in cursor.get("retry", {}).items()}
    waiting = set(retry)  # failed in an earlier pass: read first by the live run
    pages: dict[str, str] = {str(k): str(v) for k, v in cursor.get("pages", {}).items()}
    _set_seats(conn)
    bills = _bills(conn)
    seats = _seats(conn)
    results: list[RunResult] = []

    since = day - timedelta(days=RECENT_DAYS)
    recent = {
        f"{b.session}/{b.key}" for b in bills if b.last_action_on and b.last_action_on >= since
    }

    def save() -> None:
        done = {s: c.isoformat() if c else None for s, c in sorted(cutoffs.items())}
        # Only a recent bill's page is read again: the others' prints are dropped.
        kept = {k: v for k, v in sorted(pages.items()) if k in recent or k in retry}
        value: dict[str, Any] = {"done": done, "retry": retry}
        if kept:
            value["pages"] = kept
        save_cursor(conn, ADAPTER, AR, Cursor(value))
        conn.commit()

    fresh: set[str] = set()  # sessions read in full by this pass: no need to read them again
    for session in sorted({b.session for b in bills} - set(cutoffs)):
        started = datetime.now(UTC)
        run_id = start_run(conn, ADAPTER, AR, "backfill")
        run = _Run(conn, store, client, run_id, "backfill", seats, retry, cutoffs)
        run.pages = pages
        try:
            for bill in (b for b in bills if b.session == session):
                run.bill(bill, "backfill")
        except BaseException as e:
            conn.rollback()  # the failed statement aborted the transaction
            finish_run(
                conn, run.run_id, "failed", dict(run.counts), [{"ref": session, "error": repr(e)}]
            )
            save()
            raise
        cutoffs[session] = started
        fresh.add(session)
        save()
        results.append(_finish(conn, run))

    run = _Run(
        conn, store, client, start_run(conn, ADAPTER, AR, "live"), "live", seats, retry, cutoffs
    )
    run.pages = pages
    try:
        run.retry_waiting(waiting)
        for bill in bills:
            acted = bill.last_action_on is not None and bill.last_action_on >= since
            if acted and bill.session in cutoffs and bill.session not in fresh:
                run.bill(bill, "live")
        relink_if_changed(
            conn,
            ADAPTER,
            AR,
            fingerprint(seats),
            run.counts,
            run.errors,
            lambda: relink(conn, seats),
        )
    except BaseException as e:
        conn.rollback()  # the failed statement aborted the transaction
        finish_run(conn, run.run_id, "failed", dict(run.counts), [{"ref": "", "error": repr(e)}])
        save()
        raise
    save()
    results.append(_finish(conn, run))
    return results


def main(argv: list[str]) -> int:
    # No K-762 probe: this runner has no change list. Its first request is the bill page of the
    # first bill core calls recent, and whether a roll call appeared is only known by reading
    # each such page, so a probe would watch one arbitrary bill and call the source quiet. It
    # stays on cron; the bills runner's Recent Activities page is the source's change list.
    if argv:
        print("usage: python -m kestrel_ingest.adapters.ar_arkleg.live", file=sys.stderr)
        return 2
    conn = connect(_normalizer_url())
    client, store = PoliteClient(live_user_agent()), _store()
    try:
        results = run_votes(conn, client, store)
        heard = hearings.run_hearings_live(conn, client, store)
    finally:
        conn.close()
    if heard is not None:
        results = [*results, heard]
    for result in results:
        print(f"run {result.run_id} {ADAPTER}: {result.status} {dict(result.counts)}")
        for error in result.errors[:50]:
            print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
