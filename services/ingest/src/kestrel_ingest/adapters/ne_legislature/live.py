"""The Nebraska Legislature live runner (K-148, decision 0261; K-281, decision 0359; K-420,
decision 0478).

    python -m kestrel_ingest.adapters.ne_legislature.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab, commented out until the
owner turns it on). The site allows every page the runner reads, at `Crawl-delay: 3`, which
`PoliteClient` keeps. Each start does one of:

* **Backfill** (no cursor). It scans the introduced-legislation list of every weekday from
  January to June of the legislature's years, from its convening day to today, to learn every
  document and its Document ID. Then it reads every bill page and every recorded vote, as a
  backfill run: no events, no deliveries (AGENTS.md rule 5). Progress is saved as it goes, so a
  stopped backfill resumes.
* **Live run**, at every start while a dated `core.sessions` row of Nebraska covers today, else
  at the idle pace (`registry.idle_every`, 5 minutes, decision 0478). It reads 4 lists:
  today's agenda, today's introduced legislation, and the journal summary of today and the
  weekday before. The summary is the change list: it
  holds each bill's history rows of that journal day, so a bill page is read only when the
  bill's summary rows differ from the ones its last committed page already showed, or when the
  bill is new. A page that does not yet show its summary rows is read again after `RECHECK`.
  Then the run probes a few agenda bills (`AGENDA_PER_RUN`), retries failed bills in turn
  (`RETRY_PER_RUN`), and reads the next `SWEEP_PER_RUN` bills of a rotating sweep over every
  known bill, so a change no list shows (a new text copy, a title) is caught within a day.

Between sessions (K-420, decision 0478) an idle start is a cheap check: the same 4 lists, 4
requests and about 12 seconds at the Crawl-delay, stored only when they differ from the last
ones (`lists`). A bill is read only when the lists name it: new, or with summary rows its page
does not show yet; the agenda bills are probed only when the lists changed. The retries and the
`SWEEP_DAILY` sweep run on the first live start of each Central day (`swept_on`); the other
idle starts of the day read no bill unless the lists show a change, and an idle start that finds
nothing stores nothing but the run log (rule 4).

A page read is compared to the fingerprint of the bill's last committed page
(`parse.page_fingerprint`): an equal page is stored nowhere and commits nothing (rule 4), as a
304 would. Lists equal to the last run's are not stored again either. A changed page is stored
raw, with the recorded votes it links, before it is parsed (rule 3). A recorded vote does not
change once posted, so a vote already stored raw (`ingest.raw_objects`, by URL) is read back
from the raw store. A vote new to a live run is fetched once more by the first sweep read of
its bill within `VOTE_SETTLE`, to catch a late correction. Bills commit through the shared
committer, one transaction each.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ne_legislature import hearings
from kestrel_ingest.adapters.ne_legislature.parse import (
    NE,
    SOURCE,
    TZ,
    BillPage,
    agenda_url,
    bill_url,
    convening_day,
    covers,
    first_year,
    introduced_url,
    legislature_name,
    legislature_of,
    page_fingerprint,
    parse_bill,
    parse_bill_page,
    parse_list,
    parse_summary,
    summary_url,
    vote_url,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

RECHECK = timedelta(minutes=10)  # a page behind its summary rows is read again after this
LAG_TRIES = 6  # reads of a page behind its summary rows before the sweep is left to catch it
LAG_PER_RUN = 10  # pages behind their summary rows read again a run, least recently read first
AGENDA_PER_RUN = 4  # agenda bills probed a run, least recently read first
AGENDA_RECHECK = timedelta(minutes=30)  # an agenda bill read this recently is not probed
SWEEP_PER_RUN = 8  # in session: 288 starts a day read about 2,300 bills, every bill daily
SWEEP_DAILY = 400  # out of session, once a Central day: every bill within about 5 days
SWEEP_SKIP = timedelta(hours=1)  # the sweep passes over a bill read this recently
RETRY_PER_RUN = 5  # failed bills retried a run, in turn
BUDGET = 240.0  # seconds; in session, agenda probes and the sweep stop after this
VOTE_SETTLE = timedelta(days=2)  # a new vote is fetched once more by a sweep within this
CHUNK = 25  # bills between saved progress
SCAN_SAVE = 10  # days scanned between saved progress
LAST_MONTH = 6  # a regular session sits from January to June at most


def previous_weekday(day: date) -> date:
    back = 3 if day.weekday() == 0 else 2 if day.weekday() == 6 else 1
    return day - timedelta(days=back)


def scan_days(start: date, today: date) -> list[date]:
    """The weekdays from `start` to `today` in the session months (January to June): the days a
    bill can be introduced. A non-session weekday costs one small request."""
    out = []
    day = start
    while day <= today:
        if day.weekday() < 5 and day.month <= LAST_MONTH:
            out.append(day)
        day += timedelta(days=1)
    return out


def ensure_ne(conn: Any, legislature: int) -> None:
    """Nebraska, its one house, and the legislature's numbering session ('110'), as the Open
    States loader writes them (`on conflict do nothing`, so whichever source comes first writes
    the rows). A session this runner creates starts on its convening day."""
    ensure_jurisdiction(conn, JURISDICTIONS["ne"], {})
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'biennium', true, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (
            NE,
            str(legislature),
            legislature_name(legislature),
            convening_day(first_year(legislature)),
        ),
    )
    conn.commit()


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('ne-legislature', Nebraska), as JSON:

    * `legislature`: 109 for 2025-2026.
    * `docs`: every known document of the legislature and its Document ID ('LB737': 63128).
    * `scan`: the next day whose introduced list to read, while a scan is open.
    * `backfill`: the documents of the first run and how many are done, until it finishes.
    * `pages`: per document, the fingerprint of its last committed page.
    * `summary`: per document in the last two journal summaries, per journal day, the
      fingerprint of its rows that its committed page shows (per day, so a day's rows are not
      news again the next day, when that summary becomes the one before); `lagging`, the
      fingerprint of rows its page did not show yet, and how many reads found it so.
    * `lists`: the fingerprint of the last 4 lists stored raw.
    * `sweep`: the position of the rotating sweep in document order.
    * `settling`: per document, the votes a live run fetched new and when, until the sweep
      has fetched them once more.
    * `read`: per document read in the last day, when.
    * `retry`: per document that failed, its attempts and whether it failed in the backfill;
      `retry_after`, the last one retried.
    * `checked_at`: the last finished run.
    * `swept_on`: the Central day of the last out-of-session sweep and retries, once a day
      (K-420).
    """

    legislature: int = 0
    docs: dict[str, int] = field(default_factory=dict)
    scan: str | None = None
    backfill: dict[str, Any] | None = None
    pages: dict[str, str] = field(default_factory=dict)
    summary: dict[str, dict[str, str]] = field(default_factory=dict)
    lagging: dict[str, dict[str, Any]] = field(default_factory=dict)
    lists: str | None = None
    sweep: int = 0
    settling: dict[str, dict[str, Any]] = field(default_factory=dict)
    read: dict[str, str] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    retry_after: str | None = None
    checked_at: str | None = None
    swept_on: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        def strings(key: str) -> dict[str, str]:
            return {str(k): str(v) for k, v in (value.get(key) or {}).items()}

        return cls(
            legislature=int(value.get("legislature") or 0),
            docs={str(k): int(v) for k, v in (value.get("docs") or {}).items()},
            scan=value.get("scan"),
            backfill=value.get("backfill"),
            pages=strings("pages"),
            summary={str(k): dict(v) for k, v in (value.get("summary") or {}).items()},
            lagging={str(k): dict(v) for k, v in (value.get("lagging") or {}).items()},
            lists=value.get("lists"),
            sweep=int(value.get("sweep") or 0),
            settling={str(k): dict(v) for k, v in (value.get("settling") or {}).items()},
            read=strings("read"),
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            retry_after=value.get("retry_after"),
            checked_at=value.get("checked_at"),
            swept_on=value.get("swept_on"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "legislature": self.legislature,
            "docs": dict(sorted(self.docs.items())),
            "scan": self.scan,
            "pages": dict(sorted(self.pages.items())),
            "summary": self.summary,
            "lagging": self.lagging,
            "lists": self.lists,
            "sweep": self.sweep,
            "settling": self.settling,
            "read": self.read,
            "retry": self.retry,
            "retry_after": self.retry_after,
            "checked_at": self.checked_at,
            "swept_on": self.swept_on,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)

    def silent(self) -> set[str]:
        """Bills the backfill could not store: read live, all of their history would alert
        (rule 5), so they are read only by their retry, as a backfill."""
        return {n for n, entry in self.retry.items() if entry.get("backfill")}


def doc_order(name: str) -> tuple[str, int, str]:
    """LB before LR, then by number, then the plain bill before its A bill: 'LB737' < 'LB737A'."""
    kind = name[:2]
    digits = "".join(ch for ch in name[2:] if ch.isdigit())
    return kind, int(digits or 0), name[2 + len(digits) :]


# --- the run ---------------------------------------------------------------------------------


def cached_votes(conn: Any, store: RawStore, keys: list[int]) -> dict[int, bytes]:
    """The recorded votes among these already stored raw, in one query: by key, the latest
    body. A vote missing here is fetched."""
    get = getattr(store, "get", None)
    if not keys or get is None:
        return {}
    by_url = {vote_url(k): k for k in keys}
    cur = conn.cursor()
    cur.execute(
        "select url, (array_agg(object_key order by fetched_at desc))[1]"
        " from ingest.raw_objects where url = any(%s) and source = %s and http_status = 200"
        " group by url",
        (list(by_url), SOURCE),
    )
    rows = cur.fetchall()
    conn.commit()
    out: dict[int, bytes] = {}
    for url, object_key in rows:
        try:
            out[by_url[str(url)]] = get(str(object_key))
        except Exception:  # a missing object is fetched again
            continue
    return out


@dataclass
class _Run(RunContext):
    """The shared run context (`fast.RunContext`) with Nebraska's cursor and clock."""

    state: State = field(default_factory=State)
    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    done: set[str] = field(default_factory=set)  # bills read in this run
    rows: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # summary rows
    marks: dict[str, str] = field(default_factory=dict)  # their fingerprints
    day_marks: dict[str, dict[str, str]] = field(default_factory=dict)  # and per day

    def over_budget(self) -> bool:
        return self.session and self.clock() - self.started >= BUDGET

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, NE, self.state.cursor())

    def store_part(self, key: str, part: RawPart) -> dict[str, int]:
        return self.sink(RawObject(RawRef(SOURCE, key, {}), (part,)))

    def read_recently(self, name: str, within: timedelta) -> bool:
        at = self.state.read.get(name)
        return at is not None and datetime.fromisoformat(at) > self.now - within

    # --- reading bills ---------------------------------------------------------------------

    def read_doc(self, name: str, kind: RunKind, *, refresh_votes: bool = False) -> BillPage:
        """Fetch one bill page. When it equals the last committed page, nothing is stored or
        committed. Otherwise the page and its votes are stored raw, parsed, and committed in
        one transaction. Returns the page; raises on any failure."""
        state = self.state
        legislature = state.legislature
        key = f"{legislature}/{name}"
        page = fast.get_part(self.client, "page", bill_url(state.docs[name]))
        mark = page_fingerprint(page.body)
        settling = name in state.settling and refresh_votes
        if state.pages.get(name) == mark and not settling:
            # Byte for byte the page already committed (and stored raw): nothing to write.
            self.counts["same_page"] += 1
            state.read[name] = self.now.isoformat()
            return parse_bill_page(page.body)
        ids = self.store_part(key, page)
        parsed = parse_bill_page(page.body)
        held = cached_votes(self.conn, self.store, parsed.vote_keys)
        recheck = set(state.settling.get(name, {}).get("votes", [])) if settling else set()
        bodies: dict[int, bytes] = {}
        new_votes: list[int] = []
        for vote in parsed.vote_keys:
            if vote in held and vote not in recheck:
                bodies[vote] = held[vote]
                self.counts["votes_cached"] += 1
                continue
            part = fast.get_part(self.client, f"vote-{vote}", vote_url(vote))
            self.store_part(f"{key}/vote/{vote}", part)
            bodies[vote] = part.body
            self.counts["votes_fetched"] += 1
            if vote not in held:
                new_votes.append(vote)
        snap = parse_bill(page.body, bodies, legislature)
        done = commit_snapshot(
            self.conn,
            snap,
            run_id=self.run_id,
            run_kind=kind,
            raw_object_id=ids["page"],
            timezone=TZ,
        )
        self.counts["changed" if done.changed else "unchanged"] += 1
        self.counts["events"] += done.recorded
        state.pages[name] = mark
        if settling:
            state.settling.pop(name, None)
        if new_votes and kind == "live":
            # A vote new to a live run may still be corrected, so the first sweep read of its
            # bill fetches it once more. The backfill's votes are history.
            state.settling[name] = {"at": self.now.isoformat(), "votes": new_votes}
        state.read[name] = self.now.isoformat()
        return parsed

    def commit_docs(
        self, names: Iterable[str], kind: RunKind, *, refresh_votes: bool = False
    ) -> dict[str, BillPage]:
        """Read these bills in document order, each on its own. Returns the pages read; a
        bill that fails is queued for retry, and one bad bill never stops the run."""
        pages: dict[str, BillPage] = {}
        for name in sorted(names, key=doc_order):
            self.done.add(name)
            try:
                pages[name] = self.read_doc(name, kind, refresh_votes=refresh_votes)
                self.state.retry.pop(name, None)
                self.settle(name, pages[name])
            except Exception as e:
                self.conn.rollback()
                self.state.pages.pop(name, None)  # its next read is a full one
                key = f"{self.state.legislature}/{name}"
                self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                entry = self.state.retry.get(name, {})
                self.state.retry[name] = {
                    "attempts": int(entry.get("attempts", 0)) + 1,
                    "backfill": bool(entry.get("backfill", kind == "backfill")),
                }
        return pages

    # --- the document list -----------------------------------------------------------------

    def scan(self) -> set[str]:
        """Read the introduced lists from `scan` to today. Returns the documents new to `docs`."""
        state = self.state
        if state.scan is None:
            return set()
        new: set[str] = set()
        days = scan_days(date.fromisoformat(state.scan), self.today)
        for i, day in enumerate(days, start=1):
            part = fast.get_part(self.client, "introduced", introduced_url(day))
            self.store_part(f"{state.legislature}/introduced/{day}", part)
            for row in parse_list(part.body):
                if row.document not in state.docs:
                    new.add(row.document)
                state.docs[row.document] = row.document_id
            state.scan = (day + timedelta(days=1)).isoformat()
            self.counts["days_scanned"] += 1
            if i % SCAN_SAVE == 0:
                self.save()
        state.scan = None
        self.save()
        return new

    def day_lists(self) -> tuple[set[str], set[str], dict[str, list[tuple[str, str]]]]:
        """Today's agenda and introduced lists and the last two journal summaries. They are
        stored raw unless all four equal the last ones stored. Returns (the agenda's documents,
        the documents new to `docs`, per document its summary rows as (day, action))."""
        state = self.state
        before = previous_weekday(self.today)
        parts = (
            fast.get_part(self.client, "agenda", agenda_url(self.today)),
            fast.get_part(self.client, "introduced", introduced_url(self.today)),
            fast.get_part(self.client, "summary", summary_url(self.today)),
            fast.get_part(self.client, "summary-before", summary_url(before)),
        )
        mark = fingerprint([[p.name, p.url, page_fingerprint(p.body)] for p in parts])
        if mark != state.lists:
            self.sink(RawObject(RawRef(SOURCE, f"{state.legislature}/day/{self.today}", {}), parts))
            state.lists = mark
        else:
            self.counts["lists_unchanged"] = 1
        agenda: set[str] = set()
        new: set[str] = set()
        for part in parts:
            rows = parse_list(part.body)
            self.counts[f"listed_{part.name.replace('-', '_')}"] += len(rows)
            for row in rows:
                if part.name == "agenda":
                    agenda.add(row.document)
                if row.document not in state.docs:
                    new.add(row.document)
                state.docs[row.document] = row.document_id
        summary: dict[str, list[tuple[str, str]]] = {}
        for part, day in ((parts[3], before), (parts[2], self.today)):
            for name, texts in parse_summary(part.body).items():
                summary.setdefault(name, []).extend((day.isoformat(), t) for t in texts)
        return agenda, new, summary

    # --- backfill ----------------------------------------------------------------------------

    def run_backfill(self) -> None:
        state = self.state
        if state.backfill is None or state.backfill.get("todo") is None:
            self.scan()
            state.backfill = {"todo": sorted(state.docs, key=doc_order), "done": 0}
            self.save()
        todo = list(state.backfill["todo"])
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + CHUNK]
            self.commit_docs(chunk, "backfill")
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
        state.backfill = None
        state.sweep = 0

    # --- live --------------------------------------------------------------------------------

    def run_live(self) -> None:
        state = self.state
        new = self.scan()
        agenda, listed_new, summary = self.day_lists()
        new |= listed_new
        silent = state.silent()
        self.read_summary_bills(summary, new, silent)
        self.save()
        # Between sessions the retries and the sweep run once a Central day, and the agenda is
        # probed only when the lists changed (K-420): the other idle starts are the lists alone.
        daily = self.session or state.swept_on != self.today.isoformat()
        if daily or not self.counts["lists_unchanged"]:
            self.probe_agenda(agenda, silent)
        if daily:
            if not self.session:
                state.swept_on = self.today.isoformat()
                self.counts["swept"] = 1
            self.retry_failed(silent)
            self.save()
            self.run_sweep(silent)
        else:
            self.counts["sweep_not_due"] = 1
        day_ago = self.now - timedelta(days=1)
        state.read = {n: t for n, t in state.read.items() if datetime.fromisoformat(t) > day_ago}
        settled = self.now - VOTE_SETTLE
        state.settling = {
            n: v for n, v in state.settling.items() if datetime.fromisoformat(v["at"]) > settled
        }

    def read_summary_bills(
        self, summary: dict[str, list[tuple[str, str]]], new: set[str], silent: set[str]
    ) -> None:
        """Read each new bill, and each bill whose summary rows its committed page does not
        show yet. A page still behind its rows is read again after `RECHECK`, at most
        `LAG_PER_RUN` a run and `LAG_TRIES` times in all; after that the agenda probes and the
        sweep are left to catch it."""
        state = self.state
        self.rows = summary
        self.marks = {name: fingerprint(rows) for name, rows in summary.items()}
        self.day_marks = {
            name: {
                day: fingerprint([t for d, t in rows if d == day]) for day in {d for d, _ in rows}
            }
            for name, rows in summary.items()
        }
        # Only bills in the two summaries can change their rows; the rest are dropped.
        days = {d for rows in summary.values() for d, _ in rows}
        state.summary = {
            n: {d: m for d, m in held.items() if d in days}
            for n, held in state.summary.items()
            if n in self.marks
        }
        state.lagging = {n: m for n, m in state.lagging.items() if n in self.marks}
        wanted = set(new)
        behind: list[str] = []
        for name, mark in self.marks.items():
            if name in silent or name in state.retry or self.seen(name):
                continue
            lag = state.lagging.get(name)
            if lag is not None and lag.get("mark") == mark:
                if int(lag.get("tries", 0)) < LAG_TRIES and not self.read_recently(name, RECHECK):
                    behind.append(name)
                continue  # the summary has nothing new for it since its last read
            wanted.add(name)
        behind.sort(key=lambda n: (state.read.get(n, ""), doc_order(n)))
        wanted |= set(behind[:LAG_PER_RUN])
        wanted = (wanted - silent) & set(state.docs)
        self.counts["summary_bills"] = len(wanted - new)
        self.counts["new_bills"] = len(new - silent)
        self.commit_docs(wanted, "live")

    def seen(self, name: str) -> bool:
        """Whether a committed page of the bill showed all its rows of both summaries."""
        held = self.state.summary.get(name, {})
        return all(held.get(d) == m for d, m in self.day_marks[name].items())

    def settle(self, name: str, page: BillPage) -> None:
        """After any read of a bill in the summaries: its rows are seen when the page shows
        them all, else it is behind them."""
        state = self.state
        mark = self.marks.get(name)
        if mark is None:
            return
        if all(covers(page, date.fromisoformat(d), [t]) for d, t in self.rows[name]):
            state.summary[name] = dict(self.day_marks[name])
            state.lagging.pop(name, None)
            return
        lag = state.lagging.get(name) or {}
        tries = int(lag.get("tries", 0)) + 1 if lag.get("mark") == mark else 1
        state.lagging[name] = {"mark": mark, "tries": tries}
        self.counts["lagging"] += 1

    def probe_agenda(self, agenda: set[str], silent: set[str]) -> None:
        """A few of today's agenda bills, least recently read first: a floor action shows on
        the page even if the summary were late to list it."""
        state = self.state
        due = [
            n
            for n in agenda
            if n in state.docs
            and n not in self.done
            and n not in silent
            and n not in state.retry
            and not self.read_recently(n, AGENDA_RECHECK)
        ]
        due.sort(key=lambda n: (state.read.get(n, ""), doc_order(n)))
        picked = [] if self.over_budget() else due[:AGENDA_PER_RUN]
        self.counts["agenda_probes"] = len(picked)
        self.commit_docs(picked, "live")

    def retry_failed(self, silent: set[str]) -> None:
        """At most `RETRY_PER_RUN` failed bills, in document order after the last one tried.
        A bill the backfill could not store is retried as a backfill: its history is not news
        (rule 5)."""
        state = self.state
        queue = sorted((n for n in state.retry if n not in self.done), key=doc_order)
        if state.retry_after is not None:
            after = doc_order(state.retry_after)
            queue = [n for n in queue if doc_order(n) > after] + [
                n for n in queue if doc_order(n) <= after
            ]
        picked = queue[:RETRY_PER_RUN]
        self.counts["retried"] = len(picked)
        self.counts["retry_deferred"] = len(queue) - len(picked)
        if picked:
            state.retry_after = picked[-1]
        self.commit_docs([n for n in picked if n not in silent], "live")
        self.commit_docs([n for n in picked if n in silent], "backfill")

    def run_sweep(self, silent: set[str]) -> None:
        """The next bills of the rotation over every known bill: `SWEEP_PER_RUN` in session,
        `SWEEP_DAILY` out of it. A bill read in the last `SWEEP_SKIP` is passed over."""
        state = self.state
        order = sorted(state.docs, key=doc_order)
        if not order:
            return
        size = SWEEP_PER_RUN if self.session else SWEEP_DAILY
        at = state.sweep % len(order)
        picked: list[str] = []
        for _ in range(len(order)):
            if len(picked) >= size:
                break
            name = order[at]
            at = (at + 1) % len(order)
            if name in self.done or name in silent or name in state.retry:
                continue
            if self.read_recently(name, SWEEP_SKIP):
                continue
            picked.append(name)
        for i in range(0, len(picked), CHUNK):
            if self.over_budget():
                break
            chunk = picked[i : i + CHUNK]
            self.commit_docs(chunk, "live", refresh_votes=True)
            self.counts["sweep_bills"] += len(chunk)
            state.sweep = (order.index(chunk[-1]) + 1) % len(order)
            self.save()


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, NE, today)


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, NE).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ne-legislature"),
    ):
        return None
    legislature = legislature_of(today)
    start = convening_day(first_year(legislature)).isoformat()
    if not cursor:
        state.legislature = legislature
        state.scan = start
    elif state.backfill is None and state.legislature != legislature:
        # A new legislature numbers its bills afresh: its bills are news, so it is scanned live
        # from its convening day. Old bills that still fail are dropped with their numbering.
        state = State(legislature=legislature, scan=start, checked_at=state.checked_at)
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"
    ensure_ne(conn, state.legislature)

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
            conn, client, store, run_id, kind, now, today, session,
            state=state, clock=clock, started=clock(),
        )  # fmt: skip

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.run_backfill()
        else:
            ctx.run_live()
        state.checked_at = now.isoformat()
        ctx.save()
        ctx.counts["docs"] = len(state.docs)
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=NE,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


def run_all(conn: Any, client: Any, store: RawStore) -> RunResult | None:
    """The bill run, then the hearing step at the same pace. A hearing failure is reported
    without disturbing the bills that already committed (decision 0565)."""
    first = not bool(load_cursor(conn, SOURCE, NE).value)
    result = run_live(conn, client, store)
    if result is not None:
        try:
            hearings.run_live(conn, client, store, live=not first)
        except Exception as e:  # noqa: BLE001 - the bill run is already committed
            print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
    return result


class ListsProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the four lists a
    live run reads first — today's agenda and introduced legislation, and the journal summaries
    of today and the weekday before — with their validators and last SHA-256 kept in memory. The
    summary is the change list, so a quiet source costs only headers. A list with no bills is a
    header-only CSV, not a missing file, so it is compared like any other answer."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Any) -> bool:
        today = fast.local_today(self._now(), TZ)
        return self.state.changed(
            client,
            [
                agenda_url(today),
                introduced_url(today),
                summary_url(today),
                summary_url(previous_weekday(today)),
            ],
        )


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ne_legislature.live",
        run=run_all,
        probe=ListsProbe(),
        jurisdiction_id=NE,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
