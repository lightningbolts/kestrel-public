"""Congress live runners (K-07, spec sections 2 and 5, decision 0015).

    python -m kestrel_ingest.congress.live billstatus
    python -m kestrel_ingest.congress.live votes
    python -m kestrel_ingest.congress.live votes-backfill <congress> <session>

`billstatus` and `votes` run on the worker server from cron. With no arguments each is one run
that exits when done; with `--hours H [--every S]` it is a K-762 poller (decision 0726) that
probes every 15 seconds in session and runs a cycle only when its probe says the source changed.
`votes-backfill` is always one manual run.

* `billstatus` reads the govinfo BILLSTATUS batch RSS feed. Each item is one GPO batch and
  lists the BILLSTATUS file of every bill it changed. The runner fetches each file from the
  items newer than its cursor, parses it with `congress.billstatus.parse_bill`, and hands the
  snapshot to the shared committer (`pipeline.commit.commit_snapshot`), which records events
  through core.record_event() (AGENTS.md rules 2 and 26). Adapter id `govinfo-billstatus`,
  the same id and raw source as the K-04 backfill, so the live run owns the rows the backfill
  wrote.
  With no cursor and no finished BILLSTATUS backfill, the run is a backfill (no events,
  decision 0033).
* `votes` reads new House roll calls from the House Clerk (one file per roll call, read in order
  up to the highest number the Clerk's floor summary has named, decision 0153; probed until the
  next one is not posted when the floor runner is off) and new Senate roll calls from the
  session's vote menu, read with a conditional GET (an unchanged menu costs a 304). Each vote
  is written by `pipeline.commit.commit_bill_votes` on its bill, or by `write_loose_votes` when
  it is on no bill. Adapter id `us-votes`. The first run, with no
  cursor, loads the current session as a backfill run: no events (rule 5).
* `votes-backfill <congress> <session>` loads one past session's roll calls (every House roll
  call of its year, every vote on its Senate menu) as a backfill run, through the same code,
  without reading or writing the `votes` cursor (K-343, decision 0415). It is started by hand
  (infra/worker/job.sh congress-votes-backfill-start), not from cron.

Every payload, including the feed and the vote menu, is stored with an ingest.raw_objects row
before it is parsed (rule 3). A feed whose bytes are the ones the last run stored is not stored
again, and a posted roll call that waits for its bill is read back from the raw store on later
runs, not fetched again: a posted roll call does not change (K-290, decision 0368).
Fetches go through `PoliteClient`: robots.txt, at least one second between requests to a host,
and the rule 13 User-Agent.

Connection, storage, and fetch settings come from the environment, as for the text worker:
KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN, and
SCRAPER_CONTACT_EMAIL.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.us_house_floor.live import named_rolls
from kestrel_ingest.adapters.us_house_floor.parse import (
    floor_url as house_floor_url,
)
from kestrel_ingest.adapters.us_house_floor.parse import (
    parse_floor,
)
from kestrel_ingest.backfill.seed import US, ensure_congress
from kestrel_ingest.congress.billstatus import parse_bill
from kestrel_ingest.congress.votes import (
    HOUSE_SOURCE,
    SENATE_SOURCE,
    TZ,
    ParsedVote,
    SenateSeat,
    SenatorMatcher,
    UnsupportedVote,
    congress_session,
    house_posted,
    house_url,
    parse_house,
    parse_senate,
    parse_senate_menu,
    senate_menu_url,
    senate_posted,
    senate_url,
    senator_matcher,
)
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.http import PoliteClient, Response, live_user_agent
from kestrel_ingest.lease import LeasedConnection
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, counts_match, write_loose_votes
from kestrel_ingest.pipeline.raw_store import LocalRawStore, R2RawStore, RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import BillSnapshot

BILLSTATUS_ADAPTER = "govinfo-billstatus"
VOTES_ADAPTER = "us-votes"
FEED_URL = "https://www.govinfo.gov/rss/billstatus-batch.xml"
MAX_ATTEMPTS = 6  # runs a failed fetch or parse is retried before it is reported and dropped
PENDING_DAYS = 3  # days a vote waits for its bill before it is stored on no bill
GAP_MAX_DAYS = 2  # days a roll the floor named but the Clerk has not posted is checked again
MAX_ROLLS_PER_RUN = 1000  # a guard on the House probe loop
# The floor summary's roll call numbers drive the House half only while its runner is checking;
# past this age the House half probes blind, as before K-106.
FLOOR_MAX_AGE = timedelta(hours=1)

_HREF = re.compile(r"href=(https://[^\s<>\"']+?\.xml)")
_RETRY_STATUS = {403, 429, 500, 502, 503, 504}


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


class FetchFailed(Exception):
    pass


def eastern_today() -> date:
    return datetime.now(UTC).astimezone(ZoneInfo(TZ)).date()


def fetch(
    client: Fetcher,
    url: str,
    *,
    attempts: int = 3,
    wait: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    validators: Mapping[str, str] | None = None,
) -> Response:
    """GET with a short backoff on statuses that are usually passing (the Senate's edge network
    sometimes answers 403 to one request in many). With `validators` (an earlier answer's
    `etag` and `last_modified`), a conditional GET: an unchanged file answers 304."""
    kw: dict[str, Any] = {}
    if validators:
        kw = {"etag": validators.get("etag"), "last_modified": validators.get("last_modified")}
    resp = client.get(url, **kw)
    for i in range(1, attempts):
        if resp.status not in _RETRY_STATUS:
            break
        sleep(wait * i)
        resp = client.get(url, **kw)
    return resp


def _part(name: str, resp: Response) -> RawPart:
    return RawPart(name, resp.url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


# A BILLSTATUS sponsor's <bioguideId>, a House roll call's <legislator name-id="...">.
_BIOGUIDE_IDS = re.compile(
    rb"<bioguideId>\s*([A-Za-z0-9]+)\s*</bioguideId>|name-id=\"([A-Za-z0-9]+)\""
)
_PEOPLE_BY_BIOGUIDE = "select bioguide_id, id::text from core.people where bioguide_id = any(%s)"


class PeopleByBioguide(Mapping[str, str]):
    """Bioguide id -> core.people id, read for the ids each payload names, once per id per run.

    Every run used to read the whole people map (every person with a bioguide id: 4,332 runs,
    54.6 million rows on production in eleven days) to look up the few dozen members a feed
    batch or a roll call names (K-707, decision 0688). `load_payload` reads the ids a payload
    names in one statement before it is parsed; a lookup of an id not read yet reads it alone.
    An id with no person is remembered as missing, so it is not read again in the run. The
    map lives for one run (`_people` makes a new one per run), so a member the people import
    adds is found by the next run, as before."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self._found: dict[str, str | None] = {}

    def load(self, ids: Iterable[str]) -> None:
        wanted = sorted({i for i in ids if i and i not in self._found})
        if not wanted:
            return
        # A read between transactions is ended at once (no idle transaction left open); one
        # inside the caller's transaction is left to the caller's commit.
        idle = not getattr(self.conn, "_in_transaction", True)
        cur = self.conn.cursor()
        cur.execute(_PEOPLE_BY_BIOGUIDE, (wanted,))
        found = {str(r[0]): str(r[1]) for r in cur.fetchall()}
        if idle:
            self.conn.commit()
        for i in wanted:
            self._found[i] = found.get(i)

    def load_payload(self, body: bytes) -> None:
        """Read the people of every bioguide id the payload names, in one statement."""
        self.load((a or b).decode("ascii") for a, b in _BIOGUIDE_IDS.findall(body))

    def __getitem__(self, key: str) -> str:
        if key not in self._found:
            self.load([key])
        found = self._found.get(key)
        if found is None:
            raise KeyError(key)
        return found

    def __iter__(self) -> Iterator[str]:
        return iter([k for k, v in self._found.items() if v is not None])

    def __len__(self) -> int:
        return sum(1 for v in self._found.values() if v is not None)

    def __bool__(self) -> bool:
        # Always true: `parse_bill` reads `people or {}`, and a map that has read nobody yet
        # must still be asked.
        return True


def _people(conn: Any) -> PeopleByBioguide:
    return PeopleByBioguide(conn)


def _load_people(people: Mapping[str, str], body: bytes) -> None:
    """Read the people a payload names before it is parsed, when the map reads lazily."""
    load = getattr(people, "load_payload", None)
    if load is not None:
        load(body)


def _session_keeper(conn: Any) -> Callable[[int], None]:
    """Upsert a Congress's core.sessions row once per run, committed at once, so a bill that
    is rolled back as unchanged does not take the session row with it."""
    seen: set[int] = set()

    def ensure(congress: int) -> None:
        if congress not in seen:
            ensure_congress(conn, congress)
            conn.commit()
            seen.add(congress)

    return ensure


# --- BILLSTATUS --------------------------------------------------------------------------------


def parse_feed(xml: bytes) -> list[tuple[str, list[str]]]:
    """(guid, BILLSTATUS URLs) per batch, oldest first. A guid is
    'BILLSTATUS-<UTC time>', so string order is time order."""
    root = ET.fromstring(xml)
    items = []
    for item in root.findall("channel/item"):
        guid = (item.findtext("guid") or "").strip()
        if not guid:
            continue
        urls = list(dict.fromkeys(_HREF.findall(item.findtext("description") or "")))
        items.append((guid, urls))
    return sorted(items)


class BillstatusAdapter:
    """The govinfo BILLSTATUS batch feed behind the adapter interface (spec section 5).

    Cursor: {"through": <guid of the newest batch read>, "retry": {<url>: <attempts>}}."""

    name = BILLSTATUS_ADAPTER
    jurisdictions = [US]

    def __init__(
        self,
        client: Fetcher,
        people: Mapping[str, str],
        *,
        today: date,
        raw_sink: Callable[[RawObject], None] | None = None,
    ) -> None:
        self.client = client
        self.people = people
        self.today = today
        self.raw_sink = raw_sink
        self.skipped: list[str] = []
        self.gap = False
        self._through: str | None = None
        self._feed: str | None = None  # the SHA-256 of the feed bytes this run stored or held
        self._retry: dict[str, int] = {}
        self.quiet: set[str] = set()  # retry URLs first tried by a backfill run: no events

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        resp = fetch(self.client, FEED_URL)
        part = _part("feed", resp)
        sha = part.sha256.hex()
        held = cursor.value.get("feed")
        if self.raw_sink is not None and (resp.status != 200 or held != sha):
            self.raw_sink(RawObject(RawRef(self.name, "feed", {}), (part,)))
        self._feed = sha if resp.status == 200 else None
        if resp.status != 200:
            raise FetchFailed(f"{FEED_URL}: HTTP {resp.status}")
        items = parse_feed(resp.body)
        through = cursor.value.get("through")
        self._retry = {str(k): int(v) for k, v in cursor.value.get("retry", {}).items()}
        self.quiet = {str(u) for u in cursor.value.get("quiet", [])} & set(self._retry)
        guids = [g for g, _ in items]
        # The feed keeps about 100 batches. When the batch we last read has left it and every
        # batch in it is newer, batches in between may be gone.
        self.gap = bool(through and guids and through not in guids and guids[0] > through)
        urls: dict[str, None] = {}
        for guid, item_urls in items:
            if through is None or guid > through:
                urls.update(dict.fromkeys(item_urls))
        urls.update(dict.fromkeys(self._retry))
        self._through = guids[-1] if guids and (through is None or guids[-1] > through) else through
        return [RawRef(self.name, url, {"url": url}) for url in urls]

    def record_failures(self, failed: Iterable[str]) -> list[str]:
        """Keep failed URLs for the next run; returns those given up after MAX_ATTEMPTS."""
        failed = set(failed)
        retry: dict[str, int] = {}
        gave_up = []
        for url in sorted(failed):
            attempts = self._retry.get(url, 0) + 1
            if attempts >= MAX_ATTEMPTS:
                gave_up.append(url)
            else:
                retry[url] = attempts
        self._retry = retry
        return gave_up

    def next_cursor(self) -> Cursor:
        value: dict[str, Any] = {"retry": self._retry}
        quiet = sorted(self.quiet & set(self._retry))
        if quiet:
            value["quiet"] = quiet
        if self._through is not None:
            value["through"] = self._through
        if self._feed is not None:
            value["feed"] = self._feed
        return Cursor(value)

    def fetch(self, ref: RawRef) -> RawObject:
        url = str(ref.params["url"])
        resp = fetch(self.client, url)
        if resp.status != 200:
            raise FetchFailed(f"{url}: HTTP {resp.status}")
        return RawObject(ref, (_part("billstatus", resp),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        body = raw.part("billstatus").body
        _load_people(self.people, body)
        return [parse_bill(body, self.today, self.people)]


def _backfilled(conn: Any) -> bool:
    """True once a BILLSTATUS backfill run (K-04, or a first live-runner run) has finished."""
    cur = conn.cursor()
    # Any jurisdiction: the K-04 command logs its run with none, and this adapter is only Congress.
    cur.execute(
        "select exists (select 1 from ingest.runs where adapter = %s"
        " and kind = 'backfill' and status in ('succeeded', 'partial'))",
        (BILLSTATUS_ADAPTER,),
    )
    done = bool(cur.fetchone()[0])
    conn.commit()
    return done


def _bulk_loaded(conn: Any) -> bool:
    """True once a K-04 bulk BILLSTATUS backfill has finished. The K-04 command
    (`backfill billstatus`) loads every bill of a Congress and logs its run with no jurisdiction;
    this runner's own first run logs the Congress, and it loads only the bills in the feed."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from ingest.runs where adapter = %s and jurisdiction_id is null"
        " and kind = 'backfill' and status in ('succeeded', 'partial'))",
        (BILLSTATUS_ADAPTER,),
    )
    done = bool(cur.fetchone()[0])
    conn.commit()
    return done


def _silent_new_bills(conn: Any, counts: Counter[str]) -> Callable[[BillSnapshot], RunKind]:
    """Before the K-04 backfill, a bill core does not hold yet is history, not news: the feed
    lists a bill when anything in it changes, and its file carries every action since it was
    introduced. Such a bill is written like a backfill, with no events (rule 5, decision 0051).
    A bill core already holds stays live, so a change to it is still news."""

    def kind_of(snap: BillSnapshot) -> RunKind:
        cur = conn.cursor()
        cur.execute(
            "select exists (select 1 from core.bill_source_ids"
            " where source = %s and source_key = any(%s))",
            (snap.source, [snap.source_key, *snap.other_source_keys]),
        )
        held = bool(cur.fetchone()[0])
        if held:
            return "live"
        counts["new_bills_silent"] += 1
        return "backfill"

    return kind_of


def run_billstatus(
    conn: Any, client: Fetcher, store: RawStore, *, today: date | None = None
) -> RunResult:
    """One run of the BILLSTATUS feed. A bill that fails is retried by later runs; the feed
    cursor still moves, so one bad file never holds back the others.

    With no cursor and no finished BILLSTATUS backfill, the run is a backfill: it loads every
    bill in the feed with no events (rule 5, decision 0033). A bill that fails in a backfill run
    stays silent when a later live run retries it.

    Until a K-04 bulk backfill has finished, a live run writes each bill core does not hold yet
    with no events (`new_bills_silent` in its counts, decision 0051)."""
    cursor = load_cursor(conn, BILLSTATUS_ADAPTER, US)
    kind: RunKind = "live" if cursor.value or _backfilled(conn) else "backfill"
    run_id = start_run(conn, BILLSTATUS_ADAPTER, US, kind)
    adapter = BillstatusAdapter(client, _people(conn), today=today or eastern_today())

    def sink(raw: RawObject) -> None:
        store_raw(conn, store, run_id, raw)

    adapter.raw_sink = sink
    ensure = _session_keeper(conn)

    def prepare(snap: BillSnapshot) -> None:
        ensure(int(snap.session_identifier))

    try:
        refs = adapter.changed_since(cursor)
        quiet = adapter.quiet
        silent = [r for r in refs if kind == "backfill" or str(r.params["url"]) in quiet]
        loud = [r for r in refs if r not in silent]
        silenced: Counter[str] = Counter()
        kind_of = (
            None if kind == "backfill" or _bulk_loaded(conn) else _silent_new_bills(conn, silenced)
        )
        result = run_refs(
            conn,
            adapter,
            store,
            run_id,
            kind,
            loud,
            timezone=TZ,
            prepare=prepare,
            kind_of=kind_of,
        )
        result.counts.update(silenced)
        if silent:
            rest = run_refs(
                conn, adapter, store, run_id, "backfill", silent, timezone=TZ, prepare=prepare
            )
            result.counts.update(rest.counts)
            result.counts["skipped"] = len(adapter.skipped)
            result.errors.extend(rest.errors)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    result.counts["bills"] = len(refs)
    failed = [e["ref"] for e in result.errors]
    if kind == "backfill":
        quiet = quiet | set(failed)
    for url in adapter.record_failures(failed):
        result.errors.append({"ref": url, "error": f"gave up after {MAX_ATTEMPTS} runs"})
    adapter.quiet = quiet
    if adapter.gap:
        result.errors.append(
            {
                "ref": FEED_URL,
                "error": "the last batch read has left the feed: batches may be missing;"
                " run a BILLSTATUS backfill for the Congress",
            }
        )
    save_cursor(conn, BILLSTATUS_ADAPTER, US, adapter.next_cursor())
    result.status = "partial" if result.errors else "succeeded"
    finish_run(conn, run_id, result.status, dict(result.counts), result.errors)
    return result


# --- Roll call votes ---------------------------------------------------------------------------


def _senate_seats(conn: Any) -> list[SenateSeat]:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, split_part(coalesce(r.seat_label, ''), ',', 1),"
        " coalesce(p.family_name, ''), coalesce(p.given_name, ''), r.start_date, r.end_date"
        " from core.person_roles r join core.people p on p.id = r.person_id"
        " where r.chamber_id = 'us-upper'"
    )
    seats = [SenateSeat(r[0], r[1].strip().upper(), r[2], r[3], r[4], r[5]) for r in cur.fetchall()]
    conn.commit()
    return seats


@dataclass
class _VoteRun:
    conn: Any
    store: RawStore
    run_id: int
    kind: RunKind
    today: date
    house: Fetcher
    senate: Fetcher
    people: Mapping[str, str]
    match: SenatorMatcher
    sleep: Callable[[float], None]
    retry: dict[str, dict[str, Any]]
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)
    ensure: Callable[[int], None] = lambda _: None
    gaps: dict[str, str] = field(default_factory=dict)
    # Senate vote menus by URL: {"etag", "last_modified", "top"}, where top is the highest vote
    # number the menu listed, so a 304 still lets a listed vote that was not posted be read.
    menus: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Days a vote waits for its bill. The past-session backfill keeps no retry list, so its
    # votes do not wait (0): one whose bill is not stored goes on no bill at once.
    pending_days: int = PENDING_DAYS

    def get(self, client: Fetcher, source: str, key: str, url: str) -> tuple[Response, int]:
        resp = fetch(client, url, sleep=self.sleep)
        ids = store_raw(
            self.conn,
            self.store,
            self.run_id,
            RawObject(RawRef(source, key), (_part("vote", resp),)),
        )
        self.counts["fetched"] += 1
        return resp, ids["vote"]

    def parse(self, source: str, body: bytes) -> ParsedVote:
        if source == HOUSE_SOURCE:
            _load_people(self.people, body)
            return parse_house(body, self.people)
        return parse_senate(body, self.match)

    def commit(
        self,
        parsed: ParsedVote,
        source: str,
        raw_id: int,
        *,
        kind: RunKind,
        loose: bool = False,
    ) -> bool:
        """Write one vote. False when its bill is not stored yet (the vote waits)."""
        self.ensure(parsed.congress)
        if counts_match(parsed.vote) is False:
            self.counts["counts_mismatch"] += 1
        if parsed.bill is None or loose:
            self.counts["votes_on_no_bill"] += write_loose_votes(
                self.conn,
                [parsed.vote],
                jurisdiction_id=US,
                session_identifier=str(parsed.congress),
                run_id=self.run_id,
                raw_object_id=raw_id,
            )
            self.conn.commit()
            return True
        self.ensure(parsed.bill.congress)
        done = commit_bill_votes(
            self.conn,
            [parsed.vote],
            source=source,
            jurisdiction_id=US,
            session_identifier=str(parsed.bill.congress),
            bill_type=parsed.bill.bill.bill_type,
            base_number=parsed.bill.bill.base_number,
            run_id=self.run_id,
            run_kind=kind,
            raw_object_id=raw_id,
        )
        if done is None:
            return False
        self.counts["votes_written"] += done.written
        self.counts["events"] += done.recorded
        return True

    def handle(self, source: str, key: str, url: str, body: bytes, raw_id: int) -> None:
        """Parse and commit one vote payload; a failure or a missing bill goes to the retry
        list, which later runs work through first."""
        entry = self.retry.pop(key, None) or {"source": source, "url": url, "attempts": 0}
        if self.kind == "backfill":
            # A vote first read by the bootstrap run stays silent when a later run stores it.
            entry["backfill"] = True
        kind: RunKind = "backfill" if entry.get("backfill") else self.kind
        try:
            parsed = self.parse(source, body)
            if self.commit(parsed, source, raw_id, kind=kind):
                self.counts["votes"] += 1
                return
            since = date.fromisoformat(entry.get("waiting_since") or self.today.isoformat())
            if (self.today - since).days >= self.pending_days:
                self.commit(parsed, source, raw_id, kind=kind, loose=True)
                waited = f" after {self.pending_days} days" if self.pending_days else ""
                self.errors.append(
                    {"ref": key, "error": f"bill not stored{waited}; vote stored on no bill"}
                )
                return
            self.counts["votes_waiting_for_bill"] += 1
            # The posted payload is stored: later runs read it back (`stored_body`).
            self.retry[key] = {**entry, "waiting_since": since.isoformat(), "raw_id": raw_id}
        except UnsupportedVote:
            self.counts["skipped_unsupported"] += 1
        except Exception as e:
            self.conn.rollback()
            self._failed(key, entry, f"{type(e).__name__}: {e}")

    def _failed(self, key: str, entry: dict[str, Any], error: str) -> None:
        self.errors.append({"ref": key, "error": error})
        attempts = int(entry.get("attempts", 0)) + 1
        if attempts >= MAX_ATTEMPTS:
            self.errors.append({"ref": key, "error": f"gave up after {MAX_ATTEMPTS} runs"})
        else:
            # A failed vote is fetched again next run, not read back.
            kept = {k: v for k, v in entry.items() if k != "raw_id"}
            self.retry[key] = {**kept, "attempts": attempts}

    def stored_body(self, raw_id: int) -> bytes | None:
        """The payload of a stored raw object, checked against its SHA-256; None when the
        store cannot give it back, so the vote is fetched again."""
        cur = self.conn.cursor()
        cur.execute("select sha256, object_key from ingest.raw_objects where id = %s", (raw_id,))
        row = cur.fetchone()
        self.conn.commit()
        if row is None:
            return None
        try:
            body = self.store.get(str(row[1]))
        except Exception:  # missing from the store: fetch it again
            return None
        return body if hashlib.sha256(body).digest() == bytes(row[0]) else None

    def retry_waiting(self) -> None:
        for key, entry in sorted(self.retry.items()):
            source, url = str(entry["source"]), str(entry["url"])
            if entry.get("raw_id") is not None:
                raw_id = int(entry["raw_id"])
                body = self.stored_body(raw_id)
                if body is not None:
                    self.counts["votes_read_back"] += 1
                    self.handle(source, key, url, body, raw_id)
                    continue
            client = self.house if source == HOUSE_SOURCE else self.senate
            resp, raw_id = self.get(client, source, key, url)
            if resp.status != 200:
                self.retry.pop(key)
                self._failed(key, entry, f"{url}: HTTP {resp.status}")
                continue
            self.handle(source, key, url, resp.body, raw_id)

    def house_roll(self, year: int, roll: int) -> bool | None:
        """True if posted, False if still missing, None on a source failure."""
        key, url = f"house/{year}/{roll}", house_url(year, roll)
        resp, raw_id = self.get(self.house, HOUSE_SOURCE, key, url)
        if resp.status == 404:
            return False
        if resp.status != 200:
            self.errors.append({"ref": key, "error": f"{url}: HTTP {resp.status}"})
            return None
        if not house_posted(resp.body):
            return False
        self.handle(HOUSE_SOURCE, key, url, resp.body, raw_id)
        return True

    def house_year(self, year: int, last: int, upto: int | None = None) -> int:
        """Retry gaps oldest first, then skip missing rolls only below a known floor limit."""
        unreachable: set[str] = set()  # gaps whose check failed on the source's side this run
        for number, _ in sorted(self.gaps.items(), key=lambda item: item[1]):
            posted = self.house_roll(year, int(number))
            if posted:
                del self.gaps[number]
            elif posted is None:
                unreachable.add(number)

        for _ in range(MAX_ROLLS_PER_RUN):
            roll = last + 1
            if upto is not None and roll > upto:
                break
            posted = self.house_roll(year, roll)
            if posted is None:
                break
            if not posted:
                if upto is None or roll == upto:
                    break
                self.gaps[str(roll)] = self.today.isoformat()
            last = roll

        # Close the old year after checking both saved gaps and newly skipped rolls. A gap the
        # Clerk failed to answer for stays, and holds the cursor in the old year (`run_votes`).
        for number, first_seen in list(self.gaps.items()):
            if number in unreachable:
                continue
            if (
                year < self.today.year
                or (self.today - date.fromisoformat(first_seen)).days > GAP_MAX_DAYS
            ):
                self.errors.append({"ref": f"house/{year}/{number}", "error": "Roll never posted"})
                del self.gaps[number]
        return last

    def senate_session(self, congress: int, session: int, last: int) -> tuple[int, bool]:
        """Read the votes after `last` in one session's menu. Returns the last vote number
        read and whether the menu could be read."""
        menu_url = senate_menu_url(congress, session)
        held = self.menus.get(menu_url, {})
        resp = fetch(self.senate, menu_url, sleep=self.sleep, validators=held)
        if resp.status == 304:  # unchanged: nothing stored (rule 4); listed votes still read
            self.counts["menu_unchanged"] += 1
            numbers = list(range(last + 1, int(held.get("top", last)) + 1))
        elif resp.status != 200:
            self.errors.append({"ref": menu_url, "error": f"HTTP {resp.status}"})
            return last, False
        else:
            store_raw(
                self.conn,
                self.store,
                self.run_id,
                RawObject(
                    RawRef(SENATE_SOURCE, f"senate/{congress}/{session}/menu"),
                    (_part("vote", resp),),
                ),
            )
            self.counts["fetched"] += 1
            _, _, numbers = parse_senate_menu(resp.body)
            fresh = {
                k: v for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified)) if v
            }
            if fresh:
                self.menus[menu_url] = {**fresh, "top": max(numbers, default=last)}
            else:
                self.menus.pop(menu_url, None)
        for number in numbers:
            if number <= last:
                continue
            key = f"senate/{congress}/{session}/{number}"
            url = senate_url(congress, session, number)
            vote, raw_id = self.get(self.senate, SENATE_SOURCE, key, url)
            if vote.status == 200 and not senate_posted(vote.body):
                break  # listed in the menu but not posted yet: read it next run
            last = number
            if vote.status != 200:
                self._failed(
                    key,
                    {"source": SENATE_SOURCE, "url": url, "attempts": 0},
                    f"{url}: HTTP {vote.status}",
                )
                continue
            self.handle(SENATE_SOURCE, key, url, vote.body, raw_id)
        return last, True


def run_votes(
    conn: Any,
    house: Fetcher,
    senate: Fetcher,
    store: RawStore,
    *,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: datetime | None = None,
) -> RunResult:
    """One run of the House and Senate roll call runner.

    Cursor: {"house": {"year", "last", "gaps"?: {"<roll>": "<first seen ISO date>"}},
    "senate": {"congress", "session", "last"},
    "retry": {<key>: {"source", "url", "attempts", "waiting_since"?}},
    "menus": {<menu url>: {"etag", "last_modified", "top"}}}. With no cursor, the run is a
    backfill of the current session (no events).

    The House half reads up to the highest roll call the floor summary named (`us-house-floor`,
    decision 0153) while that runner is checking, and probes blind otherwise."""
    day = today or eastern_today()
    named = named_rolls(conn, now=now or datetime.now(UTC), max_age=FLOOR_MAX_AGE)
    cursor = load_cursor(conn, VOTES_ADAPTER, US).value
    kind: RunKind = "live" if cursor else "backfill"
    run_id = start_run(conn, VOTES_ADAPTER, US, kind)
    run = _VoteRun(
        conn=conn,
        store=store,
        run_id=run_id,
        kind=kind,
        today=day,
        house=house,
        senate=senate,
        people=_people(conn),
        match=senator_matcher(_senate_seats(conn)),
        sleep=sleep,
        retry={str(k): dict(v) for k, v in cursor.get("retry", {}).items()},
        ensure=_session_keeper(conn),
        menus={str(k): dict(v) for k, v in (cursor.get("menus") or {}).items()},
    )
    congress, session = congress_session(day)
    house_cur = dict(cursor.get("house") or {"year": day.year, "last": 0})
    senate_cur = dict(cursor.get("senate") or {"congress": congress, "session": session, "last": 0})
    try:
        run.retry_waiting()

        # House: finish the cursor's year, then go on to this year.
        def upto(year: int) -> int | None:
            return None if named is None else named.get(year, 0)

        run.gaps = dict(house_cur.get("gaps", {}))
        year = int(house_cur["year"])
        last = run.house_year(year, int(house_cur["last"]), upto(year))
        house_cur["last"] = last
        # Move on to this year once the old year has no gap left to check: gap keys are roll
        # numbers within the cursor's year.
        if year < day.year and not run.gaps:
            house_cur = {"year": day.year, "last": run.house_year(day.year, 0, upto(day.year))}
        if named is not None or run.gaps or "gaps" in house_cur:
            house_cur["gaps"] = run.gaps
        # Senate: finish the cursor's session, then go on to the current one.
        old = (int(senate_cur["congress"]), int(senate_cur["session"]))
        last, ok = run.senate_session(*old, int(senate_cur["last"]))
        senate_cur["last"] = last
        if ok and old != (congress, session):
            new_last, _ = run.senate_session(congress, session, 0)
            senate_cur = {"congress": congress, "session": session, "last": new_last}
    except Exception as e:
        conn.rollback()
        finish_run(
            conn,
            run_id,
            "failed",
            dict(run.counts),
            [{"ref": "", "error": f"{type(e).__name__}: {e}"}],
        )
        raise
    save_cursor(
        conn,
        VOTES_ADAPTER,
        US,
        Cursor({"house": house_cur, "senate": senate_cur, "retry": run.retry, "menus": run.menus}),
    )
    status = "partial" if run.errors else "succeeded"
    finish_run(conn, run_id, status, dict(run.counts), run.errors)
    return RunResult(run_id, status, run.counts, run.errors)


FIRST_CONGRESS_SEEDED = 119  # an older Congress needs its core.sessions row stored first


def session_year(congress: int, session: int) -> int:
    """The calendar year of a Congress's first or second session (the 119th's first: 2025)."""
    return 1789 + 2 * (congress - 1) + (session - 1)


def check_past_session(congress: int, session: int, today: date) -> None:
    """Raises ValueError unless (congress, session) is a regular session before today's; the
    current session belongs to the live runner (`run_votes`)."""
    if session not in (1, 2) or congress < 1:
        raise ValueError(f"no session {session} of Congress {congress}")
    if (congress, session) >= congress_session(today):
        raise ValueError(
            f"Congress {congress} session {session} is not past; the live votes runner reads it"
        )


def run_votes_backfill(
    conn: Any,
    house: Fetcher,
    senate: Fetcher,
    store: RawStore,
    *,
    congress: int,
    session: int,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> RunResult:
    """Load one past session's roll calls as a backfill run (rule 5: no events, no deliveries;
    K-343, decision 0415): every House roll call of the session's year, from 1 until the next
    is not posted, and every vote on the session's Senate menu, through the live runner's own
    `_VoteRun` methods. It never reads or writes the live cursor. A vote already stored is
    matched by its source key and written again as nothing. With no retry list to keep, a vote
    whose bill is not stored goes on no bill at once and the run reports it."""
    day = today or eastern_today()
    check_past_session(congress, session, day)
    if congress < FIRST_CONGRESS_SEEDED:
        found = rows_of(
            conn,
            "select 1 from core.sessions where jurisdiction_id = %s and identifier = %s",
            US,
            str(congress),
        )
        if not found:
            raise ValueError(f"Congress {congress} has no core.sessions row; seed it first")
    run_id = start_run(conn, VOTES_ADAPTER, US, "backfill")
    run = _VoteRun(
        conn=conn,
        store=store,
        run_id=run_id,
        kind="backfill",
        today=day,
        house=house,
        senate=senate,
        people=_people(conn),
        match=senator_matcher(_senate_seats(conn)),
        sleep=sleep,
        retry={},
        ensure=_session_keeper(conn),
        pending_days=0,
    )
    try:
        run.ensure(congress)
        year, last = session_year(congress, session), 0
        while True:  # house_year reads at most MAX_ROLLS_PER_RUN at a time
            read = run.house_year(year, last)
            if read - last < MAX_ROLLS_PER_RUN:
                break
            last = read
        run.senate_session(congress, session, 0)
    except Exception as e:
        conn.rollback()
        finish_run(
            conn,
            run_id,
            "failed",
            dict(run.counts),
            [{"ref": "", "error": f"{type(e).__name__}: {e}"}],
        )
        raise
    status = "partial" if run.errors else "succeeded"
    finish_run(conn, run_id, status, dict(run.counts), run.errors)
    return RunResult(run_id, status, run.counts, run.errors)


def rows_of(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    found = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return found


# --- poll mode (K-762, decision 0726) -----------------------------------------------------------


class BillstatusProbe:
    """The cheap check of poll mode for `billstatus`: a conditional GET of the govinfo batch feed
    the run reads first, fingerprinted by its guids. A new `lastBuildDate` with the same batches
    is not a change; a new batch is. The feed is public, so no key can reach an error message."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        return self.state.check(
            client, FEED_URL, digest=lambda body: tuple(guid for guid, _ in parse_feed(body))
        )


class VotesProbe:
    """The cheap check of poll mode for `votes`: the House floor runner's cursor (the `rolls` map
    the run stops at) and the Senate's vote menu, the menu a conditional GET fingerprinted by its
    roll call numbers. A menu that repeats the same numbers with a new stamp is not a change; a
    new roll call in either chamber is. A new House day, or a new Senate session, is a change too,
    so the probe does not wait for the first roll call of the day to appear.

    The House half fingerprints `named_rolls`, not the Clerk's floor summary: the run stops at the
    cursor's number (`upto`), so a roll call the summary has named before the floor runner has
    committed it would wake the run too early, then wait for the 5-minute sweep. When the floor
    runner is stale (`named_rolls` returns None), the probe falls back to the floor summary, the
    blind check the run itself falls back to."""

    def __init__(
        self,
        conn: Any,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.conn = conn
        self._now = now
        self.state = fast.SourceProbe()
        self.day: date | None = None
        self.menu: str | None = None
        self.rolls: dict[int, int] | None = None
        self.rolls_seen = False

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        congress, session = congress_session(today)
        menu = senate_menu_url(congress, session)
        changed = self.day is not None and today != self.day
        changed = changed or (self.menu is not None and menu != self.menu)
        self.day, self.menu = today, menu
        try:
            rolls = named_rolls(self.conn, now=self._now(), max_age=FLOOR_MAX_AGE)
        finally:
            # An idle poller holds no database connection between probes (decision 0726).
            release = getattr(self.conn, "release", None)
            if callable(release):
                release()
        if rolls is None:
            # The floor runner has not checked: probe the Clerk's summary, as the run does.
            if self.state.check(
                client, house_floor_url(today), digest=lambda body: parse_floor(body).rolls
            ):
                changed = True
        else:
            if self.rolls_seen and rolls != self.rolls:
                changed = True
            self.rolls, self.rolls_seen = rolls, True
        if self.state.check(client, menu, digest=lambda body: tuple(parse_senate_menu(body)[2])):
            changed = True
        return changed


# --- command line ------------------------------------------------------------------------------


def _normalizer_url() -> str:
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if url:
        return url
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{db}"


def _store() -> RawStore:
    if os.environ.get("R2_ACCOUNT_ID"):
        return R2RawStore.from_env()
    return LocalRawStore(Path(os.environ.get("KESTREL_RAW_DIR", "data/raw")))


USAGE = (
    "usage: python -m kestrel_ingest.congress.live billstatus|votes"
    "|votes-backfill <congress> <session>"
)


def main(argv: list[str]) -> int:
    past: tuple[int, int] | None = None
    options: tuple[float, float] | None = None
    if argv[:1] == ["votes-backfill"] and len(argv) == 3:
        try:
            past = (int(argv[1]), int(argv[2]))
            check_past_session(*past, eastern_today())
        except ValueError as e:
            print(f"{USAGE}\n{e}", file=sys.stderr)
            return 2
    elif argv and argv[0] in ("billstatus", "votes"):
        options = fast.probe_args(argv[1:])
        if argv[1:] and options is None:
            print(USAGE, file=sys.stderr)
            return 2
    else:
        print(USAGE, file=sys.stderr)
        return 2
    if options is not None:
        # K-762 (decision 0726): a subcommand's poll run stays up for --hours, probes every
        # --every seconds in session, and keeps the old cron pace between sessions.
        module = f"kestrel_ingest.congress.live {argv[0]}"
        if argv[0] == "billstatus":
            return fast.main(
                argv[1:],
                source=BILLSTATUS_ADAPTER,
                module=module,
                run=lambda conn, client, store: run_billstatus(conn, client, store),
                probe=BillstatusProbe(),
                jurisdiction_id=US,
                timezone=TZ,
                idle=600.0,
            )
        hours, every = options
        agent = live_user_agent()
        conn = LeasedConnection(lambda: connect(_normalizer_url()))
        stopping, restore = fast.stop_on_sigterm()
        try:
            counts = fast.serve(
                conn,
                PoliteClient(agent),
                _store(),
                source=VOTES_ADAPTER,
                jurisdiction_id=US,
                run=lambda c, client, store: run_votes(c, client, client, store),
                probe=VotesProbe(conn),
                seconds=hours * 3600,
                every=every,
                timezone=TZ,
                idle=300.0,
                stop=stopping.is_set,
            )
        finally:
            restore()
            conn.close()
        print(
            f"{VOTES_ADAPTER}: {counts['probes']} probes, {counts['changes']} changes,"
            f" {counts['runs']} runs"
        )
        return 0
    agent = live_user_agent()
    conn = connect(_normalizer_url())
    try:
        if argv[0] == "billstatus":
            result = run_billstatus(conn, PoliteClient(agent), _store())
        elif past is not None:
            try:
                result = run_votes_backfill(
                    conn,
                    PoliteClient(agent),
                    PoliteClient(agent, min_interval=2.0),
                    _store(),
                    congress=past[0],
                    session=past[1],
                )
            except ValueError as e:
                print(e, file=sys.stderr)
                return 2
        else:
            # The Senate's edge network is quicker to refuse bursts: two seconds between votes.
            result = run_votes(
                conn, PoliteClient(agent), PoliteClient(agent, min_interval=2.0), _store()
            )
    finally:
        conn.close()
    print(f"run {result.run_id} {argv[0]}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
