"""The Rhode Island roll call and text version runner (K-153, decision 0187).

    python -m kestrel_ingest.adapters.ri_rilegislature.live

Cron starts it every 5 minutes. In session it polls at every start; out of session, once a day
(decision 0149, section 1). Each poll:

1. **Session days.** One GET of each chamber's day list (`votes.rilegislature.gov/Votes/House`,
   `/Votes/Senate`). The host sends no ETag, so a list is stored raw only when its SHA-256
   changed (rules 3 and 4).
2. **Roll calls.** A listed day not read yet, today and yesterday (votes post through the day),
   and a day a run left cut short: one GET of the day page, stored raw when it changed. Each
   card on a bill core holds, not stored yet, costs one GET of its report, stored raw, and is
   written with `commit_bill_votes`, which records `vote.recorded` on a live run.
   `precedence.ROLL_CALL_SOURCE` names this feed for Rhode Island, so Open States' copy of the
   same roll call (same chamber, date, ayes and nays) is taken over without a second alert
   (decision 0095). A card that names no bill (attendance, the consent calendar as a whole, a
   reference the page cut short) is counted and left to Open States.
3. **Waiting roll calls** (decision 0363). A card whose bill core lacks waits in the cursor,
   with no request, until one query a run (the session's bills) shows its bill; then its day is
   read again from the raw store, not the site. It is reported and given up after `MAX_WAIT`.
   A report that failed is fetched again at most `RETRY_PER_RUN` a run, fewest tries first,
   and given up after `MAX_ATTEMPTS`.
4. **The sweep.** Each live run reads a few settled days again (`SWEEP_MIN`, or the share of
   the days that the time since the last run is of `SWEEP_EVERY`), least recently read first,
   so a roll call posted late to an old day is found within a day. An unchanged page costs its
   one GET.
5. **Text versions.** A conditional GET of the year's House and Senate text index (a 304 when
   unchanged). A changed index is stored raw and compared with the last one, read from the raw
   store: only the documents it adds, and documents waiting for a bill core now holds, go to
   the database (`commit.commit_feed_versions`): `version.added` and a `fetch_text` job on a
   live run. A document whose bill core lacks waits in the cursor, with no query of its own.

The first run (no cursor) is a backfill (rule 5): it reads every listed day and the text
indexes, writes their roll calls and versions, and records no events and queues no text jobs.
It saves its cursor after each day, so it stops at its time limit (decision 0310) or after
`MAX_REQUESTS` and the next start resumes; runs stay backfill runs until every listed day is
read. `status.rilegislature.gov` is never fetched (robots.txt disallows it).
"""

from __future__ import annotations

import hashlib
import math
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ri_rilegislature.parse import (
    PRESIDING,
    SOURCE,
    TZ,
    Card,
    ShapeChanged,
    TextDoc,
    parse_day,
    parse_days,
    parse_report,
    parse_text_index,
    surname,
    version_snap,
    vote_snap,
)
from kestrel_ingest.adapters.ri_rilegislature.urls import (
    CHAMBER_ID,
    HOUSES,
    day_url,
    list_url,
    report_url,
    text_index_url,
)
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import (
    FeedBill,
    commit_bill_votes,
    commit_feed_versions,
)
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

RI = jurisdiction_id(BY_ABBR["ri"])
MAX_REQUESTS = 900  # one run's budget: 15 minutes at 1 request per second
MAX_WAIT = timedelta(days=7)  # a roll call waits this long for its bill, then is reported
MAX_ATTEMPTS = 48  # fetches of a failing report (4 hours of 5-minute runs) before it is reported
RETRY_PER_RUN = 10  # failed reports a run fetches again, fewest tries first
SWEEP_EVERY = timedelta(days=1)  # the sweep reads every listed day again within this
SWEEP_MIN = 2  # settled days each live run reads again, at least
RECENT = timedelta(days=1)  # a day is read again while it is today or yesterday


class Roster:
    """Rhode Island legislators in core, matched by the printed surname: the one member serving
    in the chamber that day with that surname, else no one."""

    def __init__(self, rows: list[tuple[str, str, str, date, date | None]]) -> None:
        self.rows = rows  # (person id, folded surname, chamber, start, end)

    def by_name(self, raw: str, chamber_id: str, on: date) -> str | None:
        if raw.strip().lower() in PRESIDING:
            return None  # the title, not the person: who presided is not on the report
        key = surname(raw)
        found = {
            pid
            for pid, family, chamber, start, end in self.rows
            if family == key and chamber == chamber_id and start <= on and (end is None or on < end)
        }
        return found.pop() if len(found) == 1 else None


def load_roster(conn: Any) -> Roster:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, coalesce(nullif(p.family_name, ''), p.full_name), r.chamber_id,"
        " r.start_date, r.end_date from core.people p"
        " join core.person_roles r on r.person_id = p.id"
        " where r.chamber_id in ('ri-lower', 'ri-upper')"
    )
    rows = [
        (pid, surname(str(family).split()[-1]), chamber, start, end)
        for pid, family, chamber, start, end in cur.fetchall()
    ]
    conn.commit()
    return Roster(rows)


class _Budget(Exception):
    """The run spent its request budget; the next start resumes."""


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


class _Work:
    def __init__(self, ctx: RunContext, cursor: dict[str, Any], today: date) -> None:
        self.ctx = ctx
        self.today = today
        self.lists: dict[str, str] = dict(cursor.get("lists") or {})
        self.days: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (cursor.get("days") or {}).items()
        }
        self.validators: dict[str, dict[str, str]] = dict(cursor.get("validators") or {})
        self.text: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (cursor.get("text") or {}).items()
        }
        self.roster: Roster | None = None
        # When the first run (the backfill) started: a roll call taken before it is history
        # wherever it is first stored, even when its bill reaches core later (rule 5).
        self.started = datetime.fromisoformat(cursor.get("started") or ctx.now.isoformat())
        self.checked_at: str | None = cursor.get("checked_at")
        # session identifier -> (chamber letter, number) -> the bill types core holds
        self._bills: dict[str, dict[tuple[str, int], list[str]]] = {}
        self.retry_ok: set[str] = set()  # 'House:22413': failed reports this run may fetch

    def history(self, voted_at: datetime) -> bool:
        return self.ctx.kind == "backfill" or voted_at <= self.started

    @property
    def counts(self) -> Counter[str]:
        return self.ctx.counts

    def spend(self) -> None:
        if self.ctx.client.requests >= MAX_REQUESTS:
            raise _Budget()

    def get(self, url: str) -> Any:
        self.spend()
        resp = self.ctx.client.get(url)
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        return resp

    def store(self, key: str, name: str, resp: Any) -> int:
        ids = self.ctx.sink(RawObject(RawRef(SOURCE, key), (fast.part_of(name, resp),)))
        return ids[name]

    def held(self, sha: str | None) -> bytes | None:
        """A page already in the raw store by its SHA-256, read in place of a request; None
        when it is not there (then the caller fetches it)."""
        if not sha:
            return None
        try:
            body = self.ctx.store.get(object_key(SOURCE, bytes.fromhex(sha)))
        except Exception:  # missing from the store, or the store is down: fetch instead
            return None
        if _sha(body) != sha:
            return None
        self.counts["raw_reused"] += 1
        return body

    def bill_type(self, bill: FeedBill) -> str | None:
        """The bill type of the one bill core holds for a feed's reference, else None. One query
        per session a run, in place of a locked lookup per bill (find_bill's rule: none, or two,
        is no bill)."""
        held = self._bills.get(bill.session_identifier)
        if held is None:
            cur = self.ctx.conn.cursor()
            cur.execute(
                "select b.base_number, b.bill_type from core.bills b"
                " join core.sessions s on s.id = b.session_id"
                " where s.jurisdiction_id = %s and s.identifier = %s",
                (RI, bill.session_identifier),
            )
            held = {}
            for number, kind in cur.fetchall():  # bill_type is not null: its first letter
                held.setdefault((str(kind)[:1], int(number)), []).append(str(kind))
            self.ctx.conn.commit()
            self._bills[bill.session_identifier] = held
        kinds = held.get((bill.chamber_letter, bill.number), [])
        return kinds[0] if len(kinds) == 1 else None

    def checkpoint(self) -> None:
        """A backfill saves its cursor after each day, so its time limit (decision 0310) stops
        it there and the next start resumes, with nothing read twice."""
        if self.ctx.kind == "backfill":
            save_cursor(self.ctx.conn, SOURCE, RI, self.cursor(self.ctx.now, True))
            self.ctx.conn.commit()

    # --- roll calls ----------------------------------------------------------------------------

    def votes(self) -> None:
        listed: list[tuple[str, date]] = []
        for house in HOUSES:
            resp = self.get(list_url(house))
            sha = _sha(resp.body)
            if sha != self.lists.get(house):
                self.store(f"days/{house}", "list", resp)
                self.lists[house] = sha
                self.counts["lists_changed"] += 1
            listed += [(house, day) for day in parse_days(resp.body).get(house, [])]
        self.plan_retries()
        due: list[tuple[str, date]] = []  # read now: new, today or yesterday, or cut short
        ready: list[tuple[str, date]] = []  # a waiting roll call can go on: read from raw
        rest: list[tuple[str, date]] = []  # settled: the sweep reads a few
        for house, day in listed:
            state = self.days.get(f"{house}/{day.isoformat()}")
            if state is None or self.today - RECENT <= day <= self.today or state.get("open"):
                due.append((house, day))
            elif state.get("pending") and self.can_go_on(house, state["pending"]):
                ready.append((house, day))
            else:
                rest.append((house, day))
        rest.sort(key=lambda hd: self.days[f"{hd[0]}/{hd[1].isoformat()}"].get("checked") or "")
        sweep = rest[: self.sweep_size(len(listed))]
        for house, day in due:
            self.day(house, day)
            self.checkpoint()
        for house, day in ready:
            self.day(house, day, from_raw=True)
            self.checkpoint()
        for house, day in sweep:
            self.counts["days_swept"] += 1
            self.day(house, day)

    def sweep_size(self, listed: int) -> int:
        """Settled days read again each live run, so a roll call posted late to an old day is
        still found: the share of the listed days that the time since the last run is of
        SWEEP_EVERY, at least SWEEP_MIN. A backfill reads every day anyway."""
        if self.ctx.kind == "backfill" or not listed:
            return 0
        elapsed = (
            self.ctx.now - datetime.fromisoformat(self.checked_at)
            if self.checked_at
            else SWEEP_EVERY
        )
        share = max(elapsed, timedelta(0)) / SWEEP_EVERY
        return min(listed, max(SWEEP_MIN, math.ceil(listed * share)))

    def plan_retries(self) -> None:
        """The failed reports this run fetches again: at most RETRY_PER_RUN, fewest tries
        first. The rest wait, uncounted, for a later run."""
        failed: list[tuple[int, str]] = []
        for key, state in self.days.items():
            house = key.split("/", 1)[0]
            for rid, raw in (state.get("pending") or {}).items():
                entry = _entry(raw)
                if entry["why"] == "fetch":
                    failed.append((int(entry["n"]), f"{house}:{rid}"))
        failed.sort()
        self.retry_ok = {ref for _, ref in failed[:RETRY_PER_RUN]}

    def can_go_on(self, house: str, pending: dict[str, Any]) -> bool:
        """Some roll call the day holds up can be settled now, with no request for the day."""
        for rid, raw in pending.items():
            entry = _entry(raw)
            if entry["why"] == "old":  # a cursor from before decision 0363
                return True
            if entry["why"] == "fetch" and f"{house}:{rid}" in self.retry_ok:
                return True
            if entry["why"] == "bill":
                if self.ctx.now - datetime.fromisoformat(entry["since"]) >= MAX_WAIT:
                    return True  # to give it up, reported
                year, letter, number = str(entry["bill"]).split("-")
                if self.bill_type(FeedBill(year, letter, int(number))) is not None:
                    return True
        return False

    def day(self, house: str, day: date, *, from_raw: bool = False) -> None:
        key = f"{house}/{day.isoformat()}"
        state = self.days.get(key) or {}
        pending: dict[str, Any] = dict(state.get("pending") or {})
        body = self.held(state.get("sha")) if from_raw else None
        if body is None:
            resp = self.get(day_url(house, day))
            body = resp.body
            sha = _sha(body)
            if sha == state.get("sha") and not pending and not state.get("open"):
                self.counts["days_unchanged"] += 1
                self.days[key] = {**state, "checked": self.ctx.now.isoformat()}
                return
            raw_id = state.get("raw_id")
            if sha != state.get("sha") or raw_id is None:
                raw_id = self.store(f"day/{house}/{day:%Y%m%d}", "day", resp)
                self.counts["days_changed"] += 1
        else:
            sha, raw_id = str(state["sha"]), state.get("raw_id")
        done: set[int] = set(state.get("done") or [])
        complete = True
        try:
            for card in parse_day(body, house):
                if card.report_id in done:
                    continue
                if self.card(card, pending):
                    done.add(card.report_id)
        except _Budget:
            complete = False
            raise
        finally:
            # Kept even when the budget runs out mid-day, so the next start resumes here: an
            # 'open' day is read again at the next start; one holding only waiting roll calls is
            # read from the raw store once one of them can go on.
            self.days[key] = {
                "sha": sha,
                "open": not complete,
                "raw_id": raw_id,
                "done": sorted(done),
                "pending": pending,
                "checked": self.ctx.now.isoformat(),
            }

    def card(self, card: Card, pending: dict[str, Any]) -> bool:
        """Write one card's roll call. True when it is settled (written, or never will be)."""
        rid = str(card.report_id)
        if card.bill is None:
            self.counts["no_bill_ref"] += 1
            return True
        entry = _entry(pending[rid]) if rid in pending else None
        if entry and entry["why"] == "fetch" and f"{card.house}:{rid}" not in self.retry_ok:
            self.counts["retries_deferred"] += 1
            return False
        bill = FeedBill(str(card.bill.year), card.bill.chamber, card.bill.number)
        bill_type = self.bill_type(bill)
        if bill_type is None:
            self.counts["waiting_for_bill"] += 1
            ref = f"{bill.session_identifier}-{bill.chamber_letter}-{bill.number}"
            return self.wait(rid, pending, entry, "bill", ref, f"no stored bill {card.item!r}")
        try:
            resp = self.get(report_url(card.house, card.report_id))
        except fast.FetchFailed as e:  # one report's error holds up no other roll call
            self.ctx.errors.append({"ref": rid, "error": str(e)})
            return self.wait(rid, pending, entry, "fetch", "", str(e))
        raw_id = self.store(f"report/{card.house}/{card.report_id}", "report", resp)
        report = parse_report(resp.body, card.house, card.report_id)
        if self.roster is None:
            self.roster = load_roster(self.ctx.conn)
        chamber_id = CHAMBER_ID[card.house]
        people = {
            name: self.roster.by_name(name, chamber_id, report.voted_on) for name, _ in report.casts
        }
        twice = Counter(p for p in people.values() if p)
        person = {n: (p if p and twice[p] == 1 else None) for n, p in people.items()}
        snap = vote_snap(card, report, person)
        self.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
        done = commit_bill_votes(
            self.ctx.conn,
            [snap],
            source=SOURCE,
            jurisdiction_id=RI,
            session_identifier=bill.session_identifier,
            bill_type=bill_type,
            base_number=bill.number,
            run_id=self.ctx.run_id,
            run_kind="backfill" if self.history(report.voted_at) else self.ctx.kind,
            raw_object_id=raw_id,
        )
        pending.pop(rid, None)
        if done is not None:
            self.counts["changed"] += done.written
            self.counts["votes_written"] += done.written
            self.counts["events"] += done.recorded
        return True

    def wait(
        self,
        rid: str,
        pending: dict[str, Any],
        entry: dict[str, Any] | None,
        why: str,
        bill: str,
        error: str,
    ) -> bool:
        """Hold the card for a later run; give it up, reported, after MAX_WAIT for its bill or
        MAX_ATTEMPTS failed fetches. A waiting card costs no request until it can go on."""
        now = self.ctx.now
        same = entry is not None and entry["why"] == why
        since = str(entry["since"]) if same and entry else now.isoformat()
        n = (int(entry["n"]) if same and entry else 0) + 1
        if why == "bill" and now - datetime.fromisoformat(since) >= MAX_WAIT:
            pending.pop(rid, None)
            self.ctx.errors.append({"ref": rid, "error": f"{error}: gave up after {MAX_WAIT}"})
            return True
        if why == "fetch" and n >= MAX_ATTEMPTS:
            pending.pop(rid, None)
            self.ctx.errors.append({"ref": rid, "error": f"{error}: gave up after {n} tries"})
            return True
        pending[rid] = {"why": why, "n": n, "since": since, "bill": bill}
        return False

    # --- text versions -------------------------------------------------------------------------

    def versions(self, year: int) -> None:
        for house in HOUSES:
            url = text_index_url(house, year)
            key = f"{house}/{year}"
            state = self.text.setdefault(key, {})
            held = self.validators.get(url, {})
            self.spend()
            resp = self.ctx.client.get(
                url, etag=held.get("etag"), last_modified=held.get("last_modified")
            )
            docs = None
            before: set[str] | None = None  # the stems of the index last committed
            if resp.status == 404:  # the year's index is not up yet
                self.counts["no_text_index"] += 1
            elif resp.status == 304:
                self.counts["text_unchanged"] += 1
            elif resp.status != 200:
                raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
            else:
                fresh = {"etag": resp.etag, "last_modified": resp.last_modified}
                self.validators[url] = {k: v for k, v in fresh.items() if v}
                sha = _sha(resp.body)
                if sha == state.get("sha"):
                    self.counts["text_unchanged"] += 1
                else:
                    old = self.held(state.get("sha"))
                    if old is not None:
                        before = {d.stem for d in parse_text_index(old, house, year)}
                    state["raw_id"] = self.store(f"text/{house}/{year}", "index", resp)
                    state["sha"] = sha
                    docs = parse_text_index(resp.body, house, year)
                    self.counts["text_changed"] += 1
            # stem -> [url, history]: documents whose bill core lacked, kept in the cursor and
            # retried with no request once core holds the bill. One the backfill listed stays
            # history when its bill arrives.
            pending: dict[str, list[Any]] = dict(state.get("pending") or {})
            if docs is not None:
                # A document the last committed index listed was written then, or waits in
                # `pending`: only the new ones go to the database (all of them on a first read,
                # or when the old index is not in the raw store).
                listed = {d.stem for d in docs}
                pending = {stem: v for stem, v in pending.items() if stem in listed}
                live = self.ctx.kind != "backfill"
                for d in docs:
                    if (before is None or d.stem not in before) and d.stem not in pending:
                        pending[d.stem] = [d.url, not live]
            # Only the documents whose bill core now holds go to the database.
            groups: dict[bool, list[TextDoc]] = {True: [], False: []}
            waiting: dict[str, list[Any]] = {}
            for stem, (doc_url, history) in pending.items():
                d = doc_from(stem, doc_url)
                if self.bill_type(FeedBill(str(year), d.chamber, d.number)) is not None:
                    groups[bool(history)].append(d)
                else:
                    waiting[stem] = [doc_url, history]
            for history, group in groups.items():
                if not group:
                    continue
                result = commit_feed_versions(
                    self.ctx.conn,
                    [(FeedBill(str(year), d.chamber, d.number), version_snap(d)) for d in group],
                    source=SOURCE,
                    jurisdiction_id=RI,
                    run_id=self.ctx.run_id,
                    run_kind="backfill" if history else self.ctx.kind,
                    raw_object_id=state.get("raw_id"),
                )
                missing = {(b.chamber_letter, b.number) for b in result.missing}
                for d in group:
                    if (d.chamber, d.number) in missing:
                        waiting[d.stem] = [d.url, history]
                self.counts["changed"] += result.added
                self.counts["versions_added"] += result.added
                self.counts["versions_known"] += result.known
                self.counts["events"] += result.events
            state["pending"] = waiting
            self.counts["versions_waiting"] += len(waiting)

    def cursor(self, now: datetime, backfill_open: bool) -> Cursor:
        return Cursor(
            {
                "lists": self.lists,
                "days": self.days,
                "validators": self.validators,
                "text": self.text,
                "backfill_open": backfill_open,
                "started": self.started.isoformat(),
                "checked_at": now.isoformat(),
            }
        )


def _entry(raw: Any) -> dict[str, Any]:
    """A waiting roll call: why it waits ('bill': core lacks its bill, 'fetch': its report
    failed), tries, since when, and its bill ('2026-S-2994'). A bare count is a cursor from
    before decision 0363, settled at the next run."""
    if isinstance(raw, dict):
        return raw
    return {"why": "old", "n": int(raw), "since": "", "bill": ""}


def doc_from(stem: str, url: str) -> TextDoc:
    """A document back from its stem ('H7008Aaa') and URL."""
    digits = "".join(ch for ch in stem[1:] if ch.isdigit())
    return TextDoc(stem[0], int(digits), stem[1 + len(digits) :], url)


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, RI).value
    session = fast.in_session(conn, RI, today)
    backfill_open = bool(cursor.get("backfill_open"))
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=backfill_open,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("ri-rilegislature"),
    )
    if not due:
        return None
    kind: RunKind = "live" if cursor and not backfill_open else "backfill"

    def work(ctx: RunContext) -> None:
        w = _Work(ctx, cursor, today)
        cut_short = False
        try:
            w.versions(today.year)
            w.votes()
        except _Budget:
            cut_short = True
            ctx.counts["budget_spent"] += 1
        except ShapeChanged:
            # Save what was settled, then fail the run with the shape error (decision 0149).
            save_cursor(ctx.conn, SOURCE, RI, w.cursor(now, kind == "backfill"))
            ctx.conn.commit()
            raise
        still_open = kind == "backfill" and cut_short
        save_cursor(ctx.conn, SOURCE, RI, w.cursor(now, still_open))
        ctx.conn.commit()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=RI,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def _is_missing_day(resp: Any) -> bool:
    """A day not posted yet: the site answers 200 with a page that has no "Floor Votes" heading.
    Treating it as missing keeps such a page's bytes from reading as a change."""
    return b"Floor Votes" not in resp.body


class VoteProbe:
    """The cheap check of poll mode (K-762, decision 0726): the two chambers' session-day lists
    (the runner's change list; no validators, so a changed SHA-256), today's two day pages (a
    card added to a day already listed changes only that page), and the year's two text indexes
    (a conditional GET, a 304 when unchanged). A new roll call during a sitting, or a new text
    document, is seen within one probe interval; the safety sweep catches a card posted late to
    an older day. A day not posted yet is the missing state, not a change."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        changed = self.state.changed(client, [list_url(house) for house in HOUSES])
        for house in HOUSES:
            if self.state.check(client, day_url(house, today), missing=_is_missing_day):
                changed = True
        for house in HOUSES:
            if self.state.check(client, text_index_url(house, today.year)):
                changed = True
        return changed


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ri_rilegislature.live",
        run=lambda conn, client, store: run_live(conn, client, store),
        probe=VoteProbe(),
        jurisdiction_id=RI,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
