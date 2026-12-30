"""The Illinois fast adapter's live runner (K-154, decisions 0149, 0150, 0151 and 0188).

    python -m kestrel_ingest.adapters.il_ilga.live

Cron starts it every 15 minutes under `flock -n` (infra/cron/crontab, commented out until the
owner turns it on). That is as often as decision 0151 lets it read the report: the robots.txt
comment asks automated systems to prefer the FTP repository over the website.

* **First run** (no cursor): a baseline, written as a backfill run with no events and no
  deliveries (rule 5). It reads `/Legislation` for the General Assembly's ids, the weekday
  reports, the BillStatus XML listing and the text listings, stores each raw, and remembers what
  they say. It commits no bill: Open States already holds every Illinois bill, and reading all
  12,000 status pages at the 10 second Crawl-delay would take 34 hours. Each bill moves to this
  adapter the first time it changes.
* **Live runs** (events fire) while a dated `core.sessions` row covers today; out of session,
  once a day (`fast.is_due`). Each run:
  1. polls the Status of Bills report of today and of the weekday before, by conditional GET (an
     unchanged report is a 304 and stores nothing). A changed report is stored raw, and each row
     whose last action differs from the one last seen queues its bill;
  2. once a day, after the repository's nightly sync (`FULL_CHECK_AFTER`, Central), reads the
     BillStatus XML listing and the text listings. Each XML file whose time changed is read
     (at most `MAX_XML` a run, the rest wait in the cursor); a bill whose actions differ from
     those this adapter last committed, or whose version files changed, is queued;
  3. reads the status page of each queued bill (at most `MAX_PAGES` a run, oldest first), stores
     it raw, and commits the bill through the shared committer (`pipeline.runner.run_refs`).

The first write of a bill that another source (Open States) holds is the takeover (decision
0014): it is committed twice from the one page, first with only the actions dated before the
day the change was seen, as a backfill (no events), then whole, as the run's kind. The first
write takes over the rows Open States wrote without announcing them again, whatever small
differences the two copies have, and the second announces only that day's actions.

This adapter is Illinois's primary source. Open States keeps running for Illinois as the
backstop, fills the fields this adapter lacks, and still writes the roll calls.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.il_ilga import hearings, parse
from kestrel_ingest.adapters.il_ilga.parse import IL, SOURCE, TZ, Assembly, BillRef
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MAX_PAGES = 40  # status pages a run reads: 40 at 10 seconds is under 7 minutes
MAX_XML = 30  # BillStatus XML files a run reads
MAX_ATTEMPTS = 6  # runs a failing bill is retried before it is reported and dropped
FULL_CHECK_AFTER = time(0, 30)  # Central: the repository syncs at about 11:20 PM
SEEN_DAYS = 14  # a report row is remembered this long (a weekday file is reused each week)
KEEP_REBUILDS = 200  # the reports' Last-Modified times kept, to measure the rebuild cadence


def report_days(today: date) -> list[date]:
    """Today, if a weekday, and the weekday before it: the reports a run polls. The weekday
    before is read again because LIS rebuilds each weekday's file at about 11 PM, after the
    day's last poll of it."""
    days = [today] if today.weekday() < 5 else []
    back = today - timedelta(days=1)
    while back.weekday() >= 5:
        back -= timedelta(days=1)
    return [*days, back]


def convenes(number: int) -> date:
    """A General Assembly convenes on the second Wednesday of January of its odd year (Ill.
    Const. art. IV, sec. 5): January 8, 2025 for the 104th."""
    year = 2025 + 2 * (number - 104)
    first = date(year, 1, 1)
    first_wednesday = first + timedelta(days=(2 - first.weekday()) % 7)
    return first_wednesday + timedelta(days=7)


def ensure_il(conn: Any, ga: Assembly) -> None:
    """Illinois, its chambers, and the General Assembly's session, written only where no row
    exists yet (the Open States loader's own rows win)."""
    ensure_state(conn, "il")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, 'biennium', true, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (IL, ga.identifier, f"{ga.identifier} Regular Session", convenes(ga.number)),
    )
    conn.commit()


# --- state ---------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('il-ilga', Illinois), as JSON:

    * `ga`: the General Assembly and its site ids ({"number", "ga_id", "session_id"}).
    * `validators`: per report URL, its ETag and Last-Modified; `reports`: its last SHA-256.
    * `seen`: per bill ('HB1016'), the digest and day of its last report row.
    * `held`: per bill this adapter has committed, the digest of the actions it committed.
    * `queue`: bills to read, each with the day its change was seen (`on`) and its attempts.
    * `xml`: the BillStatus XML listing last read (file name -> listed time); `xml_todo`: the
      changed files not read yet, with the day of their change.
    * `versions`: per bill type, per number, the version file suffixes.
    * `full_on`: the Central day of the last full check; `rebuilds`: the reports'
      Last-Modified times; `checked_at`: the last finished run.
    """

    ga: dict[str, int] = field(default_factory=dict)
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    reports: dict[str, str] = field(default_factory=dict)
    seen: dict[str, list[str]] = field(default_factory=dict)
    held: dict[str, str] = field(default_factory=dict)
    queue: dict[str, dict[str, Any]] = field(default_factory=dict)
    xml: dict[str, str] = field(default_factory=dict)
    xml_todo: dict[str, str] = field(default_factory=dict)
    versions: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    full_on: str | None = None
    rebuilds: list[str] = field(default_factory=list)
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            ga={str(k): int(v) for k, v in (value.get("ga") or {}).items()},
            validators={str(k): dict(v) for k, v in (value.get("validators") or {}).items()},
            reports={str(k): str(v) for k, v in (value.get("reports") or {}).items()},
            seen={str(k): list(v) for k, v in (value.get("seen") or {}).items()},
            held={str(k): str(v) for k, v in (value.get("held") or {}).items()},
            queue={str(k): dict(v) for k, v in (value.get("queue") or {}).items()},
            xml={str(k): str(v) for k, v in (value.get("xml") or {}).items()},
            xml_todo={str(k): str(v) for k, v in (value.get("xml_todo") or {}).items()},
            versions={
                str(t): {str(n): list(s) for n, s in by.items()}
                for t, by in (value.get("versions") or {}).items()
            },
            full_on=value.get("full_on"),
            rebuilds=list(value.get("rebuilds") or []),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "ga": self.ga,
                "validators": self.validators,
                "reports": self.reports,
                "seen": self.seen,
                "held": self.held,
                "queue": self.queue,
                "xml": self.xml,
                "xml_todo": self.xml_todo,
                "versions": self.versions,
                "full_on": self.full_on,
                "rebuilds": self.rebuilds[-KEEP_REBUILDS:],
                "checked_at": self.checked_at,
            }
        )

    @property
    def assembly(self) -> Assembly:
        return Assembly(self.ga["number"], self.ga["ga_id"], self.ga["session_id"])

    def suffixes(self, bill: BillRef) -> list[str]:
        return self.versions.get(bill.bill_type, {}).get(str(bill.number), [])

    def enqueue(self, code: str, on: date) -> None:
        held = self.queue.get(code)
        if held is None:
            self.queue[code] = {"on": on.isoformat(), "attempts": 0}
        elif on.isoformat() < held["on"]:
            held["on"] = on.isoformat()


# --- the adapter ---------------------------------------------------------------------------------


class IllinoisAdapter:
    """One bill per ref: its status page. A bill another source holds gives two snapshots, the
    quiet takeover and the whole bill (`quiet` holds the first's id for `kind_of`)."""

    name = SOURCE
    jurisdictions = [IL]

    def __init__(self, conn: Any, client: Fetcher, state: State) -> None:
        self.conn = conn
        self.client = client
        self.state = state
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.quiet: set[int] = set()
        self.digests: dict[str, str] = {}

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:  # the live runner picks refs
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, code: str) -> RawRef:
        return RawRef(SOURCE, f"{self.state.assembly.identifier}/{code}", {"bill": code})

    def fetch(self, ref: RawRef) -> RawObject:
        bill = parse.bill_ref(ref.params["bill"])
        url = parse.status_url(self.state.assembly, bill)
        return RawObject(ref, (fast.get_part(self.client, "status", url),))

    def _held_here(self, bill: BillRef) -> bool:
        """This adapter already wrote the bill, or nobody has: no takeover is needed."""
        cur = self.conn.cursor()
        cur.execute(
            "select exists (select 1 from core.bill_source_ids where source = %s"
            " and source_key = %s) or not exists (select 1 from core.bills b"
            " join core.sessions s on s.id = b.session_id where s.jurisdiction_id = %s"
            " and s.identifier = %s and b.bill_type = %s and b.base_number = %s)",
            (
                SOURCE,
                parse.source_key(self.state.assembly, bill),
                IL,
                self.state.assembly.identifier,
                bill.bill_type,
                bill.number,
            ),
        )
        found = bool(cur.fetchone()[0])
        self.conn.commit()
        return found

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        code = raw.ref.params["bill"]
        bill = parse.bill_ref(code)
        page = parse.status_page(raw.part("status").body)
        self.digests[code] = parse.actions_digest(page.actions)
        ga = self.state.assembly
        suffixes = self.state.suffixes(bill)
        whole = parse.snapshot(ga, bill, page, suffixes)
        if self._held_here(bill):
            return [whole]
        on = date.fromisoformat(self.state.queue.get(code, {}).get("on") or date.max.isoformat())
        takeover = parse.snapshot(ga, bill, page, suffixes, before=on)
        self.quiet.add(id(takeover))
        return [takeover, whole]

    def kind_of(self, kind: RunKind) -> Callable[[BillSnapshot], RunKind]:
        return lambda snap: "backfill" if id(snap) in self.quiet else kind


# --- the run -------------------------------------------------------------------------------------


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _listed_day(listed: str) -> date:
    """'11/23/2026 11:20 PM' -> its day."""
    return datetime.strptime(listed, "%m/%d/%Y %I:%M %p").date()


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)

    def keep(self, key: str, part: RawPart) -> None:
        """Store one list or listing raw before it is parsed (rule 3)."""
        self.sink(RawObject(RawRef(SOURCE, key, {}), (part,)))

    def read_assembly(self) -> None:
        part = fast.get_part(self.client, "legislation", parse.legislation_url())
        self.keep("legislation", part)
        ga = parse.assembly(part.body)
        if self.state.ga and self.state.ga.get("number") != ga.number:
            # A new General Assembly: its bills are new, so nothing carries over.
            self.state = State(checked_at=self.state.checked_at)
        self.state.ga = {"number": ga.number, "ga_id": ga.ga_id, "session_id": ga.session_id}
        ensure_il(self.conn, ga)

    # --- the reports -------------------------------------------------------------------------

    def poll_reports(self, *, baseline: bool) -> None:
        state = self.state
        for day in report_days(self.today):
            weekday = parse.WEEKDAYS[day.weekday()]
            url = parse.report_url(weekday)
            part = fast.fetch_if_changed(self.client, "report", url, state.validators)
            if part is None:
                self.counts["reports_unchanged"] += 1
                continue
            sha = _sha(part.body)
            if state.reports.get(url) == sha:  # new validators, same bytes
                self.counts["reports_unchanged"] += 1
                continue
            self.keep(f"report/{weekday}", part)
            found = parse.report(part.body)
            modified = state.validators.get(url, {}).get("last_modified")
            if modified:
                state.rebuilds.append(f"{weekday} {modified}")
            self.counts["reports_changed"] += 1
            self.counts["report_rows"] += len(found.rows)
            for row in found.rows:
                code = row.bill.code
                digest = row.digest()
                if state.seen.get(code, [None])[0] == digest:
                    continue
                state.seen[code] = [digest, row.acted_on.isoformat()]
                if not baseline:
                    state.enqueue(code, row.acted_on)
                    self.counts["queued_report"] += 1
            state.reports[url] = sha
        oldest = (self.today - timedelta(days=SEEN_DAYS)).isoformat()
        state.seen = {c: v for c, v in state.seen.items() if v[1] >= oldest}

    # --- the nightly full check --------------------------------------------------------------

    def full_check_due(self) -> bool:
        local = self.now.astimezone(ZoneInfo(TZ))
        if self.state.full_on == local.date().isoformat():
            return False
        return local.time() >= FULL_CHECK_AFTER or self.state.full_on is None

    def read_listings(self, *, baseline: bool) -> None:
        """The XML listing (changed files go to `xml_todo`) and the text listings (a bill whose
        version files changed is queued)."""
        state = self.state
        ga = state.assembly
        part = fast.get_part(self.client, "xml listing", parse.xml_dir_url(ga))
        self.keep("xml-listing", part)
        listed = parse.listing(part.body)
        for name, when in listed.items():
            if state.xml.get(name) != when and parse.xml_bill(ga, name) is not None:
                if not baseline:
                    state.xml_todo[name] = _listed_day(when).isoformat()
        state.xml = {n: w for n, w in listed.items() if parse.xml_bill(ga, n) is not None}
        for bill_type in parse.TYPES:
            url = parse.text_dir_url(ga, bill_type)
            part = fast.get_part(self.client, f"text listing {bill_type}", url)
            self.keep(f"text-listing/{bill_type}", part)
            found = parse.text_versions(ga, bill_type, list(parse.listing(part.body)))
            fresh = {str(n): s for n, s in found.items()}
            old = state.versions.get(bill_type, {})
            if not baseline:
                for number, suffixes in fresh.items():
                    code = f"{bill_type}{number}"
                    if old.get(number) != suffixes and code in state.held:
                        state.enqueue(code, self.today)
                        self.counts["queued_versions"] += 1
            state.versions[bill_type] = fresh
        state.full_on = self.now.astimezone(ZoneInfo(TZ)).date().isoformat()
        self.counts["xml_changed"] = len(state.xml_todo)

    def read_xml(self) -> None:
        state = self.state
        ga = state.assembly
        for name in sorted(state.xml_todo)[:MAX_XML]:
            on = date.fromisoformat(state.xml_todo[name])
            bill = parse.xml_bill(ga, name)
            assert bill is not None
            try:
                part = fast.get_part(self.client, "xml", parse.xml_dir_url(ga) + name)
                self.keep(f"xml/{bill.code}", part)
                digest = parse.actions_digest(parse.bill_xml_actions(part.body))
            except (fast.FetchFailed, parse.ShapeChanged) as e:
                self.errors.append({"ref": name, "error": f"{type(e).__name__}: {e}"})
                state.xml_todo.pop(name)
                continue
            state.xml_todo.pop(name)
            self.counts["xml_read"] += 1
            if state.held.get(bill.code) != digest:
                state.enqueue(bill.code, on)
                self.counts["queued_xml"] += 1

    # --- the bills ---------------------------------------------------------------------------

    def read_bills(self) -> None:
        state = self.state
        codes = sorted(state.queue, key=lambda c: (state.queue[c]["on"], c))[:MAX_PAGES]
        if not codes:
            return
        adapter = IllinoisAdapter(self.conn, self.client, state)
        refs = [adapter.ref(c) for c in codes]
        result = run_refs(
            self.conn,
            adapter,
            self.store,
            self.run_id,
            self.kind,
            refs,
            timezone=TZ,
            kind_of=adapter.kind_of(self.kind),
        )
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["bills"] += len(codes)
        failed = {e["ref"].split("/", 1)[1]: e for e in result.errors}
        for code in codes:
            if code not in failed:
                state.queue.pop(code)
                if code in adapter.digests:
                    state.held[code] = adapter.digests[code]
                continue
            entry = state.queue[code]
            entry["attempts"] = int(entry.get("attempts", 0)) + 1
            if entry["attempts"] >= MAX_ATTEMPTS:
                state.queue.pop(code)
                error = f"gave up after {entry['attempts']} runs: {failed[code]['error']}"
                self.errors.append({"ref": code, "error": error})
        self.counts["queue"] = len(state.queue)


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, IL).value
    state = State.load(cursor)
    session = fast.in_session(conn, IL, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("il-ilga"),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"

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
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        baseline = kind == "backfill"
        if baseline or not ctx.state.ga or ctx.full_check_due():
            ctx.read_assembly()
        ctx.poll_reports(baseline=baseline)
        if baseline or ctx.full_check_due():
            ctx.read_listings(baseline=baseline)
        if not baseline:
            ctx.read_xml()
            ctx.read_bills()
        ctx.state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, IL, ctx.state.cursor())
        ctx.counts["queue"] = len(ctx.state.queue)
        ctx.counts["xml_todo"] = len(ctx.state.xml_todo)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=IL,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class ReportProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the Status of
    Bills reports the live run polls first, today's when it is a weekday and the weekday before.
    The site sends validators, so an unchanged report is a 304 and stores nothing (rule 4); the
    report's own rows are what the run compares, so a rebuilt file is a change."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        changed = False
        for day in report_days(today):
            weekday = parse.WEEKDAYS[day.weekday()]
            if self.state.check(client, parse.report_url(weekday)):
                changed = True
        return changed


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.il_ilga.live",
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store)
        ),
        probe=ReportProbe(),
        jurisdiction_id=IL,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
