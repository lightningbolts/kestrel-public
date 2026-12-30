"""The Vermont roll call runner (decision 0098).

Run as `python -m kestrel_ingest.adapters.vt_legislature.live`.

Open States misses about one Vermont roll call in five, and reads the member table from a path
the site's robots.txt disallows, so this runner reads roll calls from the General Assembly's
own pages. It reads only the bienniums from 2025-2026 on whose bills core holds (the Open
States loader writes them), and writes each roll call with `commit_bill_votes`, the path the
Congress runner uses (rule 26). Vermont is in `precedence.ROLL_CALL_SOURCE`, so a roll call
Open States stored first is taken over without a second vote.recorded.

* Roll call summaries are numbered pages. Each pass reads from the first number it has not
  read until `LOOKAHEAD` numbers in a row are missing or fail. A failed number waits in the
  retry list.
* The names come from the House or Senate Journal page the summary links. A journal not
  posted yet, or one whose names do not add up to the summary's totals, leaves the roll call
  stored with its totals and no casts; later runs read it again until `MAX_CASTS`, and a
  mismatch is reported. While the journal it waits for is still not posted, a later run asks
  only for that journal (once per run, however many roll calls wait for it) and leaves the
  summary alone, reading the summary again every `RECHECK` runs in case its journal link
  changed (K-232, decision 0310). At the site's 30-second Crawl-delay a summary request is
  half a minute of the run.
* A biennium it has not read before is read as a backfill run: no events, no alerts (rule 5).
  The cursor keeps the time that backfill started; a roll call taken before it is history
  wherever it is first stored, so it never alerts. Later runs are live.
* A roll call that fails is retried by later runs until `MAX_ATTEMPTS`; one whose bill core does
  not hold yet, until `MAX_NO_BILL`. One that names no bill (a confirmation) is skipped.
* A roll call whose journal is posted but does not add up waits the same way: while the
  journal's bytes are the ones it was matched against, the summary is not read again (every
  `RECHECK` runs it is), and the journal is not stored again (decision 0368).
* A number or a journal the site does not have (a 404) is not stored. A biennium whose session
  has ended (its end date is past) is read by the first pass of each day only.
* Each pass links stored casts that have no person to the legislators core now holds, by the
  site's PersonID saved on the cast.

Every page is stored raw before parsing (rule 3). Requests go through PoliteClient: robots.txt,
its Crawl-delay of 30 seconds, and the rule 13 User-Agent. The database connection is a
`lease.LeasedConnection`, given back during each 30-second wait and opened again to write
(decision 0310).
"""

from __future__ import annotations

import hashlib
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.vt_legislature import hearings
from kestrel_ingest.adapters.vt_legislature.parse import (
    CHAMBER_ID,
    SOURCE,
    TZ,
    Block,
    SiteMember,
    Summary,
    find_casts,
    journal_blocks,
    journal_name,
    journal_url,
    match_member,
    parse_people,
    parse_summary,
    people_url,
    person_id_of,
    roll_call_url,
    session_year,
    source_key,
    vote_snap,
)
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.congress.live import _normalizer_url, _store
from kestrel_ingest.db import connect
from kestrel_ingest.fast.live import CountingClient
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
from kestrel_ingest.snapshot import CastPosition, VoteSnap

ADAPTER = "vt-legislature-votes"
VT = jurisdiction_id(BY_ABBR["vt"])
FIRST_YEAR = 2026  # earlier bienniums stay with Open States (decision 0098)
LOOKAHEAD = 3  # missing or failed numbers in a row that end a scan
MAX_ATTEMPTS = 12  # runs a failed roll call is retried before it is reported and dropped
MAX_NO_BILL = 84  # a week of runs for a roll call whose bill the Open States load lacks
MAX_CASTS = 84  # runs a stored roll call waits for its journal names
RECHECK = 8  # a roll call waiting on an unposted journal reads its summary again every 8 runs


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


class NoBill(Exception):
    """The roll call's bill is not in core yet."""


@dataclass(frozen=True)
class Member:
    person_id: str
    site_id: str | None  # the site's PersonID
    chamber_id: str
    start: date
    end: date | None

    def serving(self, chamber_id: str, on: date) -> bool:
        return (
            self.chamber_id == chamber_id
            and self.start <= on
            and (self.end is None or on < self.end)
        )


def _members(conn: Any) -> list[Member]:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, r.chamber_id, r.start_date, r.end_date,"
        " (select string_agg(l ->> 'url', ' ') from jsonb_array_elements(p.links) l)"
        " from core.people p join core.person_roles r on r.person_id = p.id"
        " where r.chamber_id in ('vt-lower', 'vt-upper')"
    )
    members = []
    for pid, chamber, start, end, urls in cur.fetchall():
        site = None
        for url in (urls or "").split():
            site = site or person_id_of(url)
        members.append(Member(pid, site, chamber, start, end))
    conn.commit()
    return members


def by_site_id(members: list[Member], site_id: str, chamber_id: str, on: date) -> str | None:
    found = {m.person_id for m in members if m.site_id == site_id and m.serving(chamber_id, on)}
    return found.pop() if len(found) == 1 else None


def _years(conn: Any) -> dict[int, str]:
    """The bienniums whose bills core holds, by the site's year, with their session identifier."""
    cur = conn.cursor()
    cur.execute(
        "select s.identifier from core.sessions s where s.jurisdiction_id = %s"
        " and exists (select 1 from core.bills b where b.session_id = s.id)",
        (VT,),
    )
    years = {
        y: str(r[0])
        for r in cur.fetchall()
        if (y := session_year(str(r[0]))) is not None and y >= FIRST_YEAR
    }
    conn.commit()
    return years


def _ended(conn: Any) -> dict[str, date | None]:
    """Each Vermont session's end date, by identifier."""
    cur = conn.cursor()
    cur.execute("select identifier, end_date from core.sessions where jurisdiction_id = %s", (VT,))
    found = {str(r[0]): r[1] for r in cur.fetchall()}
    conn.commit()
    return found


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:16]


def _unique(person: list[str | None]) -> list[str | None]:
    """Drop a person matched by two names on one roll call: neither cast is theirs."""
    seen = Counter(p for p in person if p)
    return [p if p and seen[p] == 1 else None for p in person]


def _part(name: str, resp: Response) -> RawPart:
    return RawPart(name, resp.url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


@dataclass
class _Run:
    conn: Any
    store: RawStore
    client: Fetcher
    run_id: int
    kind: RunKind
    members: list[Member]
    sessions: dict[int, str]
    cutoffs: dict[str, str | None]  # year -> when its backfill started
    retry: dict[str, dict[str, Any]]
    skip: set[str]
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)
    # (year, journal) -> (blocks, raw object id, sha), or None when it is not posted
    journals: dict[tuple[int, str], tuple[list[Block], int, str] | None] = field(
        default_factory=dict
    )
    people: dict[tuple[int, str], list[SiteMember]] = field(default_factory=dict)
    mismatch: str | None = None  # why the roll call just read has no names
    # "<year>/<n>" -> [journal name, chamber] for a stored roll call whose journal is not
    # posted, or [journal name, chamber, sha, raw object id] for one whose journal, with those
    # bytes, does not add up
    waits: dict[str, list[str]] = field(default_factory=dict)

    def get(self, name: str, key: str, url: str) -> tuple[Response, int]:
        resp, raw_id = self.fetch(name, key, url)
        if raw_id is None:
            raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
        return resp, raw_id

    def fetch(
        self, name: str, key: str, url: str, held: dict[str, int] | None = None
    ) -> tuple[Response, int | None]:
        """Fetch and store one page. A 404 (a number not taken yet, a journal not posted) is not
        stored. A 200 whose SHA-256 is in `held` is stored already, as that raw object."""
        resp = self.client.get(url)
        self.counts["fetched"] += 1
        if resp.status == 404:
            self.counts["not_there"] += 1
            return resp, None
        if resp.status == 200 and held and _sha(resp.body) in held:
            self.counts["journal_not_stored"] += 1
            return resp, held[_sha(resp.body)]
        ids = store_raw(
            self.conn, self.store, self.run_id, RawObject(RawRef(SOURCE, key), (_part(name, resp),))
        )
        return resp, ids[name]

    def stored(self, key: str) -> bool:
        cur = self.conn.cursor()
        cur.execute("select 1 from core.votes where source_key = %s", (key,))
        found = cur.fetchone() is not None
        self.conn.commit()
        return found

    def silent(self, year: int, snap: VoteSnap) -> bool:
        """History stays silent wherever it is first stored (rule 5)."""
        if self.kind == "backfill":
            return True
        cutoff = self.cutoffs.get(str(year))
        if not cutoff or snap.voted_at is None:
            return False
        return snap.voted_at < datetime.fromisoformat(cutoff)

    def journal(self, year: int, name: str, chamber: str) -> tuple[list[Block], int, str] | None:
        """The journal's roll call blocks, its raw object id and its SHA-256, once per run.
        None when the journal is not posted yet."""
        if (year, name) not in self.journals:
            held = {
                w[2]: int(w[3])
                for ref, w in self.waits.items()
                if ref.startswith(f"{year}/") and len(w) == 4 and w[0] == name
            }
            url = journal_url(year, name)
            resp, raw_id = self.fetch("journal", f"{year}/journal/{name}", url, held)
            if resp.status == 404:
                self.journals[(year, name)] = None
            elif resp.status != 200 or raw_id is None:
                raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
            else:
                blocks = journal_blocks(resp.body, chamber)
                self.journals[(year, name)] = (blocks, raw_id, _sha(resp.body))
        return self.journals[(year, name)]

    def site_members(self, year: int, chamber: str) -> list[SiteMember]:
        if (year, chamber) not in self.people:
            resp, _ = self.get("people", f"{year}/people/{chamber}", people_url(year, chamber))
            if resp.status != 200:
                raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
            self.people[(year, chamber)] = parse_people(resp.body)
        return self.people[(year, chamber)]

    def casts(
        self, year: int, summary: Summary, names: list[tuple[str, CastPosition]]
    ) -> list[tuple[str, CastPosition, str | None, str | None]]:
        site = self.site_members(year, summary.chamber)
        chamber_id = CHAMBER_ID[summary.chamber]
        on = summary.voted_at.date()
        rows: list[tuple[str, CastPosition, str | None]] = []
        for name, pos in names:
            member = match_member(name, summary.chamber, site)
            if member is None:
                rows.append((name, pos, None))
                continue
            printed = (
                member.last if summary.chamber == "Senate" else f"{member.last} of {member.town}"
            )
            rows.append((printed, pos, member.person_id))
        person = _unique(
            [by_site_id(self.members, s, chamber_id, on) if s else None for _, _, s in rows]
        )
        twice = Counter(s for _, _, s in rows if s)
        return [
            (name, pos, p, s if s and twice[s] == 1 else None)
            for (name, pos, s), p in zip(rows, person, strict=True)
        ]

    def roll_call(self, year: int, n: int) -> str:
        """Read roll call n: 'missing' when the site has no such number, 'skipped' when it names
        no bill, 'pending' when it was stored without its journal names, else 'done'."""
        resp, raw_id = self.fetch("roll_call", f"{year}/roll-call/{n}", roll_call_url(year, n))
        if resp.status == 404:
            return "missing"
        if resp.status != 200 or raw_id is None:
            raise RuntimeError(f"{resp.url}: HTTP {resp.status}")
        summary = parse_summary(resp.body, n)
        if summary is None:
            return "missing"
        if summary.bill is None:
            self.skip.add(source_key(year, n))
            self.counts["no_bill"] += 1
            return "skipped"
        found = self.journal(year, journal_name(summary), summary.chamber)
        names = find_casts(found[0], summary) if found else None
        casts = self.casts(year, summary, names) if names else []
        snap = vote_snap(year, summary, casts)
        ref = f"{year}/{n}"
        if found is None:
            self.waits[ref] = [journal_name(summary), summary.chamber]
        elif names is None:
            self.waits[ref] = [journal_name(summary), summary.chamber, found[2], str(found[1])]
        else:
            self.waits.pop(ref, None)
        if found is None:
            self.counts["journal_not_posted"] += 1
        elif names is None:
            self.counts["journal_mismatch"] += 1
            self.mismatch = f"no block in {journal_name(summary)} adds up to {summary.counts}"
        if counts_match(snap) is False:
            self.counts["counts_mismatch"] += 1
        self.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            self.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=VT,
            session_identifier=self.sessions[year],
            bill_type=summary.bill.bill_type,
            base_number=summary.bill.number,
            run_id=self.run_id,
            run_kind="backfill" if self.silent(year, snap) else self.kind,
            # The journal, once its names are in: a stored roll call is rewritten when its
            # payload changes, so the names replace a totals-only row.
            raw_object_id=found[1] if names and found else raw_id,
        )
        if done is None:
            raise NoBill(f"{self.sessions[year]} {summary.bill.key} is not in core")
        self.counts["votes_written"] += done.written
        self.counts["events"] += done.recorded
        return "done" if names else "pending"

    def attempt(self, year: int, n: int) -> bool:
        """Read one roll call, catching its failure. False when the site has no such number, or
        when the fetch failed: a run of failures (an outage) then ends the scan like a run of
        missing numbers, and the failed numbers wait in the retry list for the next run."""
        ref = f"{year}/{n}"
        entry = self.retry.get(ref, {"attempts": 0})
        attempts = int(entry["attempts"]) + 1
        self.mismatch = None
        if waiting := self.still_waiting(year, ref, entry, attempts):
            self.counts[waiting] += 1
            self._again(ref, year, n, attempts, MAX_CASTS, {"casts": True}, keep=True)
            return True
        try:
            outcome = self.roll_call(year, n)
        except Exception as e:
            self.conn.rollback()
            cap = MAX_NO_BILL if isinstance(e, NoBill) else MAX_ATTEMPTS
            self.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
            self._again(ref, year, n, attempts, cap, {})
            return isinstance(e, NoBill)  # the roll call exists; its bill is not stored yet
        if outcome == "pending":
            if self.mismatch and attempts == 1:  # reported once, then retried quietly
                self.errors.append({"ref": ref, "error": self.mismatch})
            self._again(ref, year, n, attempts, MAX_CASTS, {"casts": True}, keep=True)
            return True
        self.retry.pop(ref, None)
        return outcome != "missing"

    def still_waiting(self, year: int, ref: str, entry: dict[str, Any], attempts: int) -> str:
        """A stored roll call waits for a journal that is still not posted, or for one that did
        not add up and still has the same bytes: its summary need not be read again this run
        (but is, every RECHECK runs). Returns the count to add, or "" to read it."""
        held = self.waits.get(ref)
        if not entry.get("casts") or held is None or attempts % RECHECK == 0:
            return ""
        try:
            found = self.journal(year, held[0], held[1])
        except Exception:  # noqa: BLE001 - the full read below reports the failure
            self.conn.rollback()
            return ""
        if found is None:
            return "journal_still_not_posted" if len(held) == 2 else ""
        return "journal_unchanged" if len(held) == 4 and found[2] == held[2] else ""

    def _again(
        self,
        ref: str,
        year: int,
        n: int,
        attempts: int,
        cap: int,
        extra: dict[str, Any],
        keep: bool = False,
    ) -> None:
        if attempts >= cap:
            self.retry.pop(ref, None)
            if not keep:
                self.skip.add(source_key(year, n))
            self.errors.append({"ref": ref, "error": f"gave up after {cap} runs"})
        else:
            self.retry[ref] = {"attempts": attempts, **extra}

    def year(self, year: int, state: dict[str, Any]) -> None:
        retried = sorted(r for r in list(self.retry) if r.startswith(f"{year}/"))
        for ref in retried:
            self.attempt(year, int(ref.split("/")[1]))

        def waiting(n: int) -> bool:
            """Not stored, not skipped, and not just retried."""
            key = source_key(year, n)
            return f"{year}/{n}" not in retried and key not in self.skip and not self.stored(key)

        n, misses = int(state.get("next", 1)), 0
        while misses < LOOKAHEAD:
            if not waiting(n + misses):
                n, misses = n + misses + 1, 0
                continue
            if self.attempt(year, n + misses):
                n, misses = n + misses + 1, 0
            else:
                misses += 1
        state["next"] = n


def relink(conn: Any, members: list[Member]) -> int:
    """Link stored Vermont casts that have no person, by the site's PersonID saved on the cast,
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
    for cast_id, vote_id, member, chamber_id, on in cur.fetchall():
        person = by_site_id(members, member, chamber_id, on)
        if person is not None:
            found.append((cast_id, vote_id, person))
    twice = Counter((vote, person) for _, vote, person in found)
    changed = link_casts_to(cur, [(c, p) for c, v, p in found if twice[(v, p)] == 1])
    conn.commit()
    return changed


def run_votes(
    conn: Any, client: Fetcher, store: RawStore, now: datetime | None = None
) -> list[RunResult]:
    """One pass: a backfill run for each biennium in core not read yet, then a live run over
    those already read, unless every one of them has ended and was read today. Cursor:
    {"years": {"<year>": {"backfill": <ISO time>, "next": <n>, "read_on": <date>}}, "retry":
    {"<year>/<n>": {"attempts", "casts"?}}, "skip": [<source key>, ...], "waits": {...}}."""
    today = (now or datetime.now(UTC)).astimezone(ZoneInfo(TZ)).date().isoformat()
    cursor = load_cursor(conn, ADAPTER, VT).value
    years_state: dict[str, dict[str, Any]] = {
        str(k): dict(v) for k, v in dict(cursor.get("years", {})).items()
    }
    retry: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in cursor.get("retry", {}).items()}
    skip: set[str] = set(cursor.get("skip", []))
    waits: dict[str, list[str]] = {
        str(k): [str(x) for x in v] for k, v in dict(cursor.get("waits", {})).items()
    }
    sessions = _years(conn)
    results: list[RunResult] = []
    if not sessions:
        return results
    members = _members(conn)

    def save() -> None:
        value: dict[str, Any] = {"years": years_state, "retry": retry, "skip": sorted(skip)}
        kept = {k: v for k, v in sorted(waits.items()) if retry.get(k, {}).get("casts")}
        if kept:
            value["waits"] = kept
        save_cursor(conn, ADAPTER, VT, Cursor(value))
        conn.commit()

    def make(kind: RunKind) -> _Run:
        run_id = start_run(conn, ADAPTER, VT, kind)
        cutoffs = {k: v.get("backfill") for k, v in years_state.items()}
        run = _Run(conn, store, client, run_id, kind, members, sessions, cutoffs, retry, skip)
        run.waits = waits  # shared by the pass's runs, like retry
        return run

    fresh: set[int] = set()
    for year in sorted(y for y in sessions if str(y) not in years_state):
        state: dict[str, Any] = {"backfill": datetime.now(UTC).isoformat(), "read_on": today}
        run = make("backfill")
        try:
            run.year(year, state)
        except BaseException as e:
            conn.rollback()  # the failed statement aborted the transaction
            errors = [{"ref": str(year), "error": repr(e)}]
            finish_run(conn, run.run_id, "failed", dict(run.counts), errors)
            save()
            raise
        years_state[str(year)] = state
        fresh.add(year)
        save()
        results.append(_finish(conn, run))

    ends = _ended(conn)

    def due(year: int) -> bool:
        ended = ends.get(sessions[year])
        if ended is None or ended.isoformat() >= today:
            return True
        return years_state[str(year)].get("read_on") != today

    live_years = sorted(y for y in sessions if y not in fresh)
    if live_years and not any(due(y) for y in live_years):
        return results  # every biennium has ended and was read today
    run = make("live")
    try:
        for year in live_years:
            if due(year):
                run.year(year, years_state[str(year)])
                years_state[str(year)]["read_on"] = today
        relink_if_changed(
            conn,
            ADAPTER,
            VT,
            fingerprint(members),
            run.counts,
            run.errors,
            lambda: relink(conn, members),
        )
    except BaseException as e:
        conn.rollback()  # the failed statement aborted the transaction
        finish_run(conn, run.run_id, "failed", dict(run.counts), [{"ref": "", "error": repr(e)}])
        save()
        raise
    save()
    results.append(_finish(conn, run))
    return results


def _finish(conn: Any, run: _Run) -> RunResult:
    status = "partial" if run.errors else "succeeded"
    finish_run(conn, run.run_id, status, dict(run.counts), run.errors)
    return RunResult(run.run_id, status, run.counts, run.errors)


# K-762 (decision 0726): no poll probe. This runner has no change list, feed or index: its first
# request is roll call number n, the next unread one, and a number not taken yet answers 404,
# which would be a cheap request. The reason is the site's 30-second Crawl-delay: a probe every
# 15 seconds would take every other slot from the sequential read, so it stays on cron.


def main(argv: list[str]) -> int:
    if argv:
        print("usage: python -m kestrel_ingest.adapters.vt_legislature.live", file=sys.stderr)
        return 2
    url = _normalizer_url()
    conn = LeasedConnection(lambda: connect(url))  # held only while it writes (decision 0310)
    client = CountingClient(PoliteClient(live_user_agent()))
    client.lease = conn  # each 30-second wait gives the connection back
    try:
        results = run_votes(conn, client, _store())
        if results:
            try:
                hearings.run_live(conn, client, _store())
            except Exception as e:  # noqa: BLE001 - the vote run is already committed
                print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
    finally:
        conn.close()
    if not results:
        print(f"{ADAPTER}: not due (out of session, read today)")
    for result in results:
        print(f"run {result.run_id} {ADAPTER}: {result.status} {dict(result.counts)}")
        for error in result.errors[:50]:
            print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
