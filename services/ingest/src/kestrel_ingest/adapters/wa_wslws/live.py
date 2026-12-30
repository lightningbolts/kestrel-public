"""The Washington fast adapter's live runner (K-05b, spec sections 2 and 5, decision 0020).

    python -m kestrel_ingest.adapters.wa_wslws.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). Each start does one of:

* **Backfill.** With no cursor, the run lists every bill of the current biennium
  (GetLegislationByYear for both years) and writes them as a backfill run: no events
  (AGENTS.md rule 5). Progress is saved every few bills, so a stopped backfill resumes.
* **Live run** (`ingest.runs.kind` 'live', so events fire), when a dated `core.sessions` row of
  Washington covers today (the K-06 and K-13 rule). Out of session the run happens every 5
  minutes (its idle pace, decisions 0461 and 0477); the other starts print "not due" and write
  nothing.

A live run finds what changed since its cursor with three requests. They are the cheap check
of an idle start (decision 0477): when nothing changed, the run makes only these three, fetches
no bill, and stores nothing, because each feed's bytes match the ones last stored.

1. GetLegislativeStatusChangesByDateRange from the cursor day to today. The source filters on
   the day a line was entered, so a late line with an older action date still shows up. The
   cursor keeps a digest of every line it has committed, so a bill is fetched only when it has
   a line the runner has not committed yet.
2. GetLegislationIntroducedSince the cursor day (new bills and new substitute versions).
3. GetCommitteeMeetings for the next three weeks. A meeting that is new or whose date, room,
   cancellation, or RevisedDate changed has its agenda read (GetCommitteeMeetingItems), and
   every bill on the old and new agenda is fetched, so hearings follow.

It then fetches only those bills through the existing adapter (six requests each), plus bills
that failed before (`retry`) and bills whose floor vote line has no roll call yet (`votes`):
their GetRollCalls payload is read again every 10 minutes for up to 3 days, and the bill is
fetched when it changed, with that payload, not a second request for it. Every payload is
stored with an `ingest.raw_objects` row before it is parsed (rule 3), and every bill goes
through the shared committer (`pipeline.runner.run_refs`). A feed or roll call poll whose
bytes are the ones last stored is not stored again (K-290, decision 0368).

Once a Pacific day (`daily_on`) the run also reloads the members and committees (`roster`,
about 40 WSLWS requests and each committee's leg.wa.gov page for its titles, decision 0714) and
queues the committee reports (`reports`) of bills with a committee report action in the last 3
days. In session, queued reports are read only while the run is under its time budget, so they
never delay the next status change.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.adapter import (
    Fetcher,
    WashingtonAdapter,
    bill_number,
)
from kestrel_ingest.adapters.wa_wslws.parse import SOURCE, TZ, biennium_identifier
from kestrel_ingest.adapters.wa_wslws.parse import current_biennium as current_biennium
from kestrel_ingest.adapters.wa_wslws.reports import fetch_reports, load_reports
from kestrel_ingest.adapters.wa_wslws.roster import fetch_roster, load_roster
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import counts_match, link_sponsors
from kestrel_ingest.pipeline.committees import link_wa as link_wa_committees
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

_NS = {"w": endpoints.NS}

DAILY = fast.DAILY
SLACK = fast.SLACK
MEETING_WINDOW = timedelta(days=21)  # how far ahead the runner reads committee meetings
VOTE_RECHECK = timedelta(minutes=10)  # how often a bill waiting for a roll call is read again
VOTE_WAIT = timedelta(days=3)  # how long a floor vote line waits for its roll call
REPORT_LOOKBACK = timedelta(days=3)  # committee report actions whose reports are read daily
REPORT_ATTEMPTS = 3
BUDGET = 100.0  # seconds; in session, optional work starts only before this
BACKFILL_CHUNK = 25  # bills between saved backfill progress
_VOTE_LINE = re.compile(r"\byeas, (\d+); nays, (\d+)")


def local_today(now: datetime) -> date:
    return fast.local_today(now, TZ)


def ref_key(biennium: str, number: int) -> str:
    return f"{biennium}/{number}"


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


def _text(el: ET.Element, tag: str) -> str:
    return (el.findtext(f"w:{tag}", "", _NS) or "").strip()


# --- parsing the change feeds ------------------------------------------------------------------


def status_digests(xml: bytes) -> dict[int, list[str]]:
    """Per bill number, one digest per history line in a status change feed. The second of
    two identical lines gets its own digest, so a repeat entered later is still new."""
    seen: Counter[tuple[int, str]] = Counter()
    out: dict[int, list[str]] = {}
    for el in ET.fromstring(xml).findall("w:LegislativeStatus", _NS):
        number = bill_number(_text(el, "BillId"))
        if number is None:
            continue
        line = (_text(el, "BillId"), _text(el, "HistoryLine"), _text(el, "ActionDate"))
        seen[(number, "\x1f".join(line))] += 1
        n = seen[(number, "\x1f".join(line))]
        out.setdefault(number, []).append(_digest("status", *line, str(n)))
    return out


def introduced_digests(xml: bytes, biennium: str) -> dict[int, list[str]]:
    """Per bill number, one digest per introduced version (SHB 2289 is a new version of
    HB 2289) in the biennium."""
    out: dict[int, list[str]] = {}
    for el in ET.fromstring(xml).findall("w:Legislation", _NS):
        if _text(el, "Biennium") != biennium:
            continue
        number = bill_number(_text(el, "BillId"))
        if number is None:
            continue
        out.setdefault(number, []).append(
            _digest("introduced", _text(el, "BillId"), _text(el, "IntroducedDate"))
        )
    return out


def meeting_digests(xml: bytes) -> dict[str, str]:
    """Per agenda id, a digest of what a hearing row shows: date, place, cancellation,
    committees, and the source's revision time."""
    out: dict[str, str] = {}
    for el in ET.fromstring(xml).findall("w:CommitteeMeeting", _NS):
        agenda = _text(el, "AgendaId")
        if not agenda:
            continue
        committees = ",".join(_text(c, "Id") for c in el.findall("w:Committees/w:Committee", _NS))
        out[agenda] = _digest(
            *(_text(el, t) for t in ("Date", "Room", "Building", "Cancelled", "RevisedDate")),
            committees,
        )
    return out


def agenda_numbers(xml: bytes, biennium: str) -> list[int]:
    numbers: set[int] = set()
    for el in ET.fromstring(xml).findall("w:CommitteeMeetingItem", _NS):
        biennium_of = _text(el, "Biennium")
        number = bill_number(_text(el, "BillId"))
        if number is not None and (not biennium_of or biennium_of == biennium):
            numbers.add(number)
    return sorted(numbers)


def listing_numbers(xml: bytes, biennium: str) -> set[int]:
    """Bill numbers in a GetLegislationByYear list, for the biennium."""
    numbers: set[int] = set()
    for el in ET.fromstring(xml).findall("w:LegislationInfo", _NS):
        if _text(el, "Biennium") != biennium:
            continue
        number = bill_number(_text(el, "BillId"))
        if number is not None:
            numbers.add(number)
    return numbers


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('wa-wslws', Washington), as JSON:

    * `biennium`, and `through`: the first day of the next status change window.
    * `seen`: per bill key ('2025-26/1710'), the feed digests already committed.
    * `retry`: per bill key, the runs that failed it and whether it failed in the backfill.
    * `agendas`: per agenda id, the meeting digest and the bills on it (null until read).
    * `votes`: per bill key, a floor vote line waiting for its roll call.
    * `feeds`: per change feed URL, the SHA-256 of the bytes last stored from it.
    * `reports`: per bill key, queued committee report reads and their failed attempts.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at` (last finished run) and `daily_on` (last daily roster and report refresh).
    """

    biennium: str = ""
    through: str | None = None
    seen: dict[str, list[str]] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    agendas: dict[str, dict[str, Any]] | None = None
    votes: dict[str, dict[str, Any]] = field(default_factory=dict)
    feeds: dict[str, str] = field(default_factory=dict)
    reports: dict[str, int] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None
    daily_on: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            biennium=str(value.get("biennium", "")),
            through=value.get("through"),
            seen={str(k): list(v) for k, v in (value.get("seen") or {}).items()},
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            agendas=None
            if value.get("agendas") is None
            else {str(k): dict(v) for k, v in value["agendas"].items()},
            votes={str(k): dict(v) for k, v in (value.get("votes") or {}).items()},
            feeds={str(k): str(v) for k, v in (value.get("feeds") or {}).items()},
            reports={str(k): int(v) for k, v in (value.get("reports") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
            daily_on=value.get("daily_on"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "biennium": self.biennium,
            "through": self.through,
            "seen": self.seen,
            "retry": self.retry,
            "agendas": self.agendas,
            "votes": self.votes,
            "feeds": self.feeds,
            "reports": self.reports,
            "checked_at": self.checked_at,
            "daily_on": self.daily_on,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


# --- the adapter and the run ---------------------------------------------------------------------


@dataclass(frozen=True)
class Parsed:
    rollcalls_sha: str
    waiting_vote: date | None  # the oldest recent floor vote line with no roll call


class LiveAdapter(WashingtonAdapter):
    """The K-05 adapter, noting per bill whether a recent floor vote still lacks its roll
    call."""

    def __init__(self, client: Fetcher, biennium: str, today: date) -> None:
        super().__init__(client, biennium, today=lambda: today)
        self.parsed: dict[str, Parsed] = {}
        self.held: dict[str, RawPart] = {}

    def _get(self, name: str, url: str) -> RawPart:
        """A payload the run already fetched (a changed GetRollCalls) is not asked for again;
        it is stored with the bill's other parts."""
        held = getattr(self, "held", {}).pop(url, None)
        return held if held is not None else super()._get(name, url)

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        snaps = super().parse(raw)
        sha = hashlib.sha256(raw.part("rollcalls").body).hexdigest()
        waiting = None
        for snap in snaps:
            waiting = waiting_vote(snap, self.today())
        self.parsed[raw.ref.key] = Parsed(sha, waiting)
        return snaps


def waiting_vote(snap: BillSnapshot, today: date) -> date | None:
    """The date of the oldest floor vote line ('Third reading, passed; yeas, 57; nays, 39')
    from the last VOTE_WAIT days that has no roll call on that day with those ayes, or whose
    roll call's casts do not add up (its alerts are held, so keep fetching for a correction)."""
    oldest = None
    for action in snap.actions:
        m = _VOTE_LINE.search(action.description)
        if not m or not today - VOTE_WAIT <= action.acted_on <= today:
            continue
        ayes = int(m[1])
        if not any(
            v.voted_on == action.acted_on
            and v.reported_counts.get("aye") == ayes
            and counts_match(v) is not False
            for v in snap.votes
        ):
            oldest = action.acted_on if oldest is None else min(oldest, action.acted_on)
    return oldest


@dataclass
class Discovery:
    """What one live run found to fetch, from the change feeds."""

    numbers: set[int]
    feed: dict[int, list[str]]
    agendas: dict[str, dict[str, Any]]
    errors: list[dict[str, str]]
    counts: Counter[str]


def _get(client: Fetcher, name: str, url: str) -> RawPart:
    return fast.get_part(client, name, url)


def discover(
    client: Fetcher,
    state: State,
    today: date,
    sink: Callable[[RawObject], object],
) -> Discovery:
    """Read the three change feeds (stored raw first) and the agendas of changed meetings.
    A feed whose bytes are the ones last stored from its URL (`state.feeds`) is not stored
    again; it is parsed as stored. A failed feed raises; a failed agenda keeps its old digest,
    so the next run reads it."""
    biennium = state.biennium
    begin = date.fromisoformat(state.through) if state.through else today
    parts = (
        _get(client, "status_changes", endpoints.status_changes_by_date(biennium, begin, today)),
        _get(client, "introduced", endpoints.introduced_since(begin)),
        _get(client, "meetings", endpoints.committee_meetings(today, today + MEETING_WINDOW)),
    )
    held = state.feeds or {}
    fresh = tuple(p for p in parts if held.get(p.url) != p.sha256.hex())
    if fresh:
        sink(RawObject(RawRef(SOURCE, f"{biennium}/live/{begin}", {}), fresh))
    state.feeds = {p.url: p.sha256.hex() for p in parts}
    counts: Counter[str] = Counter()
    feed: dict[int, list[str]] = {}
    for source in (status_digests(parts[0].body), introduced_digests(parts[1].body, biennium)):
        for number, digests in source.items():
            feed.setdefault(number, []).extend(digests)
    numbers = {
        n
        for n, digests in feed.items()
        if not set(digests) <= set(state.seen.get(ref_key(biennium, n), []))
    }
    counts["bills_in_feed"] = len(feed)
    counts["bills_with_new_lines"] = len(numbers)

    meetings = meeting_digests(parts[2].body)
    errors: list[dict[str, str]] = []
    if state.agendas is None:
        # First live run: the backfill just read every bill's hearings. Remember the meetings
        # without reading their agendas.
        agendas: dict[str, dict[str, Any]] = {
            a: {"m": d, "bills": None} for a, d in meetings.items()
        }
        return Discovery(numbers, feed, agendas, errors, counts)
    agendas = {}
    for agenda, digest in sorted(meetings.items()):
        old = state.agendas.get(agenda)
        if old is not None and old.get("m") == digest:
            agendas[agenda] = old
            continue
        try:
            items = _get(client, "agenda", endpoints.committee_meeting_items(agenda))
            sink(RawObject(RawRef(SOURCE, f"{biennium}/agenda/{agenda}", {}), (items,)))
            on_agenda = agenda_numbers(items.body, biennium)
        except Exception as e:
            errors.append({"ref": f"agenda/{agenda}", "error": f"{type(e).__name__}: {e}"})
            if old is not None:
                agendas[agenda] = old
            continue
        counts["agendas_changed"] += 1
        numbers.update(on_agenda)
        numbers.update(int(n) for n in (old or {}).get("bills") or [])
        agendas[agenda] = {"m": digest, "bills": on_agenda}
    return Discovery(numbers, feed, agendas, errors, counts)


def in_session(conn: Any, today: date) -> bool:
    """A dated core.sessions row of Washington covers today (`fast.in_session`)."""
    return fast.in_session(conn, WA, today)


def is_due(state: State, cursor: dict[str, Any], session: bool, now: datetime) -> bool:
    """Always with no cursor or an unfinished backfill, and always in session. Out of session,
    at the registry's idle pace, 5 minutes (`fast.is_due`, decision 0477)."""
    return fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("wa-wslws"),
    )


@dataclass
class _Run(RunContext):
    """The shared run context (`fast.RunContext`) with Washington's cursor and clock."""

    state: State = field(default_factory=State)
    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    make_adapter: Callable[[Fetcher, str, date], LiveAdapter] = LiveAdapter

    def adapter(self) -> LiveAdapter:
        return self.make_adapter(self.client, self.state.biennium, self.today)

    def commit_refs(self, adapter: LiveAdapter, kind: RunKind, keys: Iterable[str]) -> set[str]:
        """Fetch, store, parse, and commit these bills. Returns the keys that failed."""
        refs = [adapter.ref(int(k.split("/")[1])) for k in sorted(keys, key=_order)]
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        # run_refs reports the adapter's running total of skipped bills; count it once.
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["skipped"] = len(adapter.skipped)
        self.errors.extend(result.errors)
        return {e["ref"] for e in result.errors}

    def over_budget(self) -> bool:
        return self.session and self.clock() - self.started >= BUDGET

    # --- backfill ----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            numbers: set[int] = set()
            start = int(state.biennium[:4])
            for year in (start, start + 1):
                if year > self.today.year:
                    continue
                part = _get(self.client, f"legislation-{year}", endpoints.legislation_by_year(year))
                self.sink(
                    RawObject(RawRef(SOURCE, f"{state.biennium}/listing/{year}", {}), (part,))
                )
                numbers |= listing_numbers(part.body, state.biennium)
            state.through = self.today.isoformat()
            state.backfill = {"numbers": sorted(numbers), "done": 0}
            save_cursor(self.conn, SOURCE, WA, state.cursor())
        adapter = self.adapter()
        todo = [int(n) for n in state.backfill["numbers"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = [ref_key(state.biennium, n) for n in todo[done : done + BACKFILL_CHUNK]]
            for key in self.commit_refs(adapter, "backfill", chunk):
                state.retry[key] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            save_cursor(self.conn, SOURCE, WA, state.cursor())
        state.backfill = None

    # --- live --------------------------------------------------------------------------------

    def live(self) -> None:
        state = self.state
        found = discover(self.client, state, self.today, self.sink)
        self.counts.update(found.counts)
        self.errors.extend(found.errors)
        biennium = state.biennium
        wanted = {ref_key(biennium, n) for n in found.numbers}
        rollcalls = self.votes_changed()
        wanted |= set(rollcalls)
        retry = set(state.retry) - wanted
        silent = {k for k in retry if state.retry[k].get("backfill")}
        self.counts["bills"] = len(wanted | retry)
        adapter = self.adapter()
        adapter.held = {part.url: part for part in rollcalls.values()}
        failed = self.commit_refs(adapter, "live", wanted | (retry - silent))
        failed |= self.commit_refs(adapter, "backfill", silent)

        for key in (wanted | retry) - failed:
            state.retry.pop(key, None)
        for key in failed:
            entry = state.retry.get(key, {})
            state.retry[key] = {**entry, "attempts": int(entry.get("attempts", 0)) + 1}
        # Remember the feed lines of every bill that did not fail; a failed bill keeps its old
        # digests, so its new lines stay new until it commits.
        seen = {}
        for number, digests in found.feed.items():
            key = ref_key(biennium, number)
            seen[key] = state.seen.get(key, []) if key in failed else sorted(set(digests))
        state.seen = seen
        state.agendas = found.agendas
        self.note_votes(adapter, failed)
        state.through = self.today.isoformat()

    def votes_changed(self) -> dict[str, RawPart]:
        """Bills waiting for a roll call whose GetRollCalls payload changed since their last
        fetch, with that payload. Each is read at most every VOTE_RECHECK and dropped after
        VOTE_WAIT. An unchanged payload is the one stored with the bill's last fetch, so it is
        not stored again; a changed one is stored with the bill (`LiveAdapter.held`)."""
        changed: dict[str, RawPart] = {}
        for key, entry in sorted(self.state.votes.items()):
            biennium, number = key.split("/")
            if date.fromisoformat(entry["line_on"]) < self.today - VOTE_WAIT:
                self.state.votes.pop(key)
                self.counts["votes_not_posted"] += 1
                continue
            if self.now - datetime.fromisoformat(entry["checked_at"]) < VOTE_RECHECK:
                continue
            try:
                part = _get(self.client, "rollcalls", endpoints.roll_calls(biennium, int(number)))
            except Exception as e:
                self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                continue
            self.counts["votes_rechecked"] += 1
            entry["checked_at"] = self.now.isoformat()
            if hashlib.sha256(part.body).hexdigest() != entry["sha"]:
                changed[key] = part
            else:
                self.counts["votes_unchanged"] += 1
        return changed

    def note_votes(self, adapter: LiveAdapter, failed: set[str]) -> None:
        for key, parsed in adapter.parsed.items():
            if key in failed:
                continue
            if parsed.waiting_vote is None:
                self.state.votes.pop(key, None)
            else:
                self.state.votes[key] = {
                    "line_on": parsed.waiting_vote.isoformat(),
                    "sha": parsed.rollcalls_sha,
                    "checked_at": self.now.isoformat(),
                }
        self.counts["votes_waiting"] = len(self.state.votes)

    # --- daily roster and committee reports --------------------------------------------------

    def daily(self) -> None:
        state = self.state
        if state.daily_on == self.today.isoformat():
            return
        state.daily_on = self.today.isoformat()
        try:
            raw = fetch_roster(self.client, state.biennium)
            ids = self.sink(raw)
            self.counts.update(
                {f"roster_{k}": v for k, v in load_roster(self.conn, raw, ids, self.run_id).items()}
            )
            # A member the roster just added may sponsor a bill no later run fetches again, so
            # link stored sponsors with no person now, quietly (decision 0102).
            linked = link_sponsors(self.conn.cursor(), WA)
            self.conn.commit()
            self.counts["sponsors_relinked"] += linked["linked"]
            # Likewise a committee the roster just added may be named by a stored action whose
            # bill is not fetched again: link it now, quietly (decision 0118).
            committees = link_wa_committees(self.conn.cursor())
            self.conn.commit()
            self.counts["action_committees_relinked"] += committees["linked"]
        except Exception as e:
            self.conn.rollback()
            self.errors.append(
                {"ref": f"{state.biennium}/roster", "error": f"{type(e).__name__}: {e}"}
            )
        for number in self.recent_reports():
            state.reports.setdefault(ref_key(state.biennium, number), 0)

    def recent_reports(self) -> list[int]:
        cur = self.conn.cursor()
        cur.execute(
            "select distinct b.base_number from core.bill_actions a"
            " join core.bills b on b.id = a.bill_id join core.sessions s on s.id = b.session_id"
            " where b.jurisdiction_id = %s and s.identifier = %s and a.removed_at is null"
            " and a.acted_on >= %s and a.classification && %s order by 1",
            (
                WA,
                biennium_identifier(self.state.biennium),
                self.today - REPORT_LOOKBACK,
                ["committee-passage", "committee-failure"],
            ),
        )
        rows = [int(r[0]) for r in cur.fetchall()]
        self.conn.commit()
        return rows

    def reports(self) -> None:
        queue = self.state.reports
        for key in sorted(queue, key=_order):
            if self.over_budget():
                break
            biennium, number = key.split("/")
            try:
                raw = fetch_reports(self.client, biennium, int(number))
                ids = self.sink(raw)
                self.counts.update(load_reports(self.conn, raw, ids, self.run_id))
                queue.pop(key)
            except Exception as e:
                self.conn.rollback()
                queue[key] += 1
                if queue[key] >= REPORT_ATTEMPTS:
                    queue.pop(key)
                    self.errors.append(
                        {
                            "ref": f"{key}/reports",
                            "error": f"gave up after {REPORT_ATTEMPTS} runs: {e}",
                        }
                    )
        self.counts["reports_queued"] = len(queue)


def _order(key: str) -> tuple[str, int]:
    biennium, number = key.split("/")
    return biennium, int(number)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
    make_adapter: Callable[[Fetcher, str, date], LiveAdapter] = LiveAdapter,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).
    `make_adapter` lets the tests replay recorded payloads as of a day."""
    now = now or datetime.now(UTC)
    today = local_today(now)
    cursor = load_cursor(conn, SOURCE, WA).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not is_due(state, cursor, session, now):
        return None
    biennium = current_biennium(today)
    if not cursor:
        state.biennium = biennium
    elif state.backfill is None and state.biennium != biennium:
        # A new biennium: its bills are new, so it starts live from the last day read. Bills of
        # the old one that still fail keep their keys and are retried.
        state.biennium = biennium
        state.seen = {}
        state.agendas = None
        state.votes = {}
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    ensure_wa(conn, biennium_identifier(state.biennium))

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
            clock=clock,
            started=clock(),
            make_adapter=make_adapter,
        )

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
            ctx.daily()
            ctx.reports()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, WA, state.cursor())
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=WA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


# --- command line ------------------------------------------------------------------------------


_normalizer_url = fast.normalizer_url
_store = fast.raw_store


class FeedProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the day's status
    change feed and the bills introduced since today, the two change lists a live run reads
    first. The service sends no validators, so `SourceProbe` compares SHA-256. Committee meetings
    keep the safety sweep's full cycle."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = local_today(self._now())
        biennium = current_biennium(today)
        urls = (
            endpoints.status_changes_by_date(biennium, today, today),
            endpoints.introduced_since(today),
        )
        return self.state.changed(client, urls)


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.wa_wslws.live",
        run=lambda conn, client, store: run_live(conn, client, store),
        probe=FeedProbe(),
        jurisdiction_id=WA,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
