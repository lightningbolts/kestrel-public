"""The Iowa fast adapter's live runner (K-131, decision 0162).

    python -m kestrel_ingest.adapters.ia_legis.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab, off until the owner turns
it on). Each start, when due (every start in session, else once a day; `fast.is_due`):

1. **Session Daily.** One fragment request for today (Central), and on the first start of a new
   day one more for the last day read, so a line filed late on that day is not lost. Each line
   (section, bill, and the action Session Daily prints) has a digest; a bill is fetched when it
   has a line the runner has not committed yet.
2. **Bills.** For each such bill: its history page and its BillBook page (2 requests), parsed
   into one snapshot and committed through the shared committer (`pipeline.runner.run_refs`).
   Iowa becomes the jurisdiction's primary source (`fast.registry`); a bill Open States wrote
   first is taken over: the same actions by their hash, the same versions by their URL, the
   sponsors quietly, so only what is new alerts. Bills Session Daily never names stay with
   Open States.
3. **Roll calls**, at most every 30 minutes: the House and Senate journals of the last three
   days. A missing journal is a 404; a journal whose SHA-256 is unchanged is not stored again.
   A new or changed one is stored raw (`ingest.raw_objects.source` 'ia-legis-journal') and every
   roll call in it is written with `commit_bill_votes`, which takes over Open States' copy of the
   same tally without a second alert (`precedence.ROLL_CALL_SOURCE`). A roll call whose names do
   not add up to its counts keeps its counts and no casts, and its alerts wait (the vote-sum
   check). A journal that cannot be read (a fetch error, a body that is not a PDF, a PDF cut
   short, or one the parser refuses) keeps no SHA, so the next pass reads it again; after
   JOURNAL_ATTEMPTS passes in a row it is reported once and then checked quietly (decision 0542).

With no cursor the run is a backfill: today's bills and the journals are written with no events
and no deliveries (rule 5). Only bills Session Daily names are read, so a first run costs a few
requests, not a crawl of the General Assembly. Every payload is stored with an
`ingest.raw_objects` row before it is parsed (rule 3).

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ia_legis import hearings
from kestrel_ingest.adapters.ia_legis.parse import (
    IA,
    JOURNAL_SOURCE,
    LOWER,
    SOURCE,
    TZ,
    UPPER,
    BillName,
    NotABill,
    bill_name,
    billbook_url,
    general_assembly,
    history_url,
    journal_url,
    parse_history,
    parse_journal,
    parse_session_daily,
    parse_versions,
    session_daily_url,
    session_identifier,
    snapshot,
    vote_snap,
)
from kestrel_ingest.adapters.ia_legis.reference import ensure_ia
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

JOURNAL_DAYS = 3  # today and the two days before
JOURNAL_EVERY = timedelta(minutes=30)
LATE_LINES = timedelta(days=7)  # how old a last-read day may be and still be read once more
MAX_ATTEMPTS = 5  # runs a failing bill is retried before it is reported and dropped
JOURNAL_ATTEMPTS = 5  # journal passes in a row a journal may fail before it is reported quietly
PDF_HEAD = 1024  # a PDF's %PDF- header may sit this far in (ISO 32000-1, 7.5.2 and Annex H)
PDF_TAIL = 2048  # and its last %%EOF this close to the end


# --- state -------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('ia-legis', Iowa), as JSON:

    * `ga`: the General Assembly being read.
    * `day`: the last day whose Session Daily was read, and `seen`: per day read, the digests of
      the lines already committed.
    * `retry`: per bill name ('HF2801'), the runs that failed it.
    * `journals`: per journal URL of the last three days, the SHA-256 of its last stored copy;
      `journals_at`: when the journals were last read.
    * `journal_retry`: per journal URL that could not be read, `{"attempts", "error", "sha"}`:
      the journal passes in a row it failed, why the last one failed, and the SHA-256 of the
      unreadable body (none for a fetch error), so the same broken bytes are not parsed again.
    * `checked_at`: the last finished run.
    """

    ga: int = 0
    day: str | None = None
    seen: dict[str, list[str]] = field(default_factory=dict)
    retry: dict[str, int] = field(default_factory=dict)
    journals: dict[str, str] = field(default_factory=dict)
    journals_at: str | None = None
    journal_retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            ga=int(value.get("ga") or 0),
            day=value.get("day"),
            seen={str(k): list(v) for k, v in (value.get("seen") or {}).items()},
            retry={str(k): int(v) for k, v in (value.get("retry") or {}).items()},
            journals={str(k): str(v) for k, v in (value.get("journals") or {}).items()},
            journals_at=value.get("journals_at"),
            journal_retry={str(k): dict(v) for k, v in (value.get("journal_retry") or {}).items()},
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "ga": self.ga,
                "day": self.day,
                "seen": self.seen,
                "retry": self.retry,
                "journals": self.journals,
                "journals_at": self.journals_at,
                "journal_retry": self.journal_retry,
                "checked_at": self.checked_at,
            }
        )


# --- the bill adapter ---------------------------------------------------------------------------


class IowaAdapter:
    """One bill per ref: its history page and its BillBook page, as one snapshot."""

    name = SOURCE
    jurisdictions = [IA]

    def __init__(self, client: Fetcher, ga: int) -> None:
        self.client = client
        self.ga = ga
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]:
        return []  # the live runner picks the bills from Session Daily

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, bill: BillName) -> RawRef:
        return RawRef(SOURCE, f"{self.ga}/{bill.name}", {"ga": self.ga, "bill": bill.name})

    def fetch(self, ref: RawRef) -> RawObject:
        ga, name = int(ref.params["ga"]), str(ref.params["bill"])
        return RawObject(
            ref,
            (
                fast.get_part(self.client, "legislation", history_url(ga, name)),
                fast.get_part(self.client, "billbook", billbook_url(ga, name)),
            ),
        )

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        bill = bill_name(str(raw.ref.params["bill"]))
        page = raw.part("legislation").body
        try:
            history = parse_history(page, bill)
        except NotABill as e:
            self.skipped.append(str(e))
            return []
        versions = parse_versions(raw.part("billbook").body, int(raw.ref.params["ga"]), bill)
        return [snapshot(history, versions, int(raw.ref.params["ga"]), page)]


# --- the run -----------------------------------------------------------------------------------


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def journal_ref(chamber: str, day: date) -> str:
    """The raw ref key of one journal, '91/HJNL/2026-10-02'."""
    return f"{general_assembly(day)}/{'HJNL' if chamber == LOWER else 'SJNL'}/{day}"


def pdf_problem(body: bytes, media_type: str | None) -> str | None:
    """Why a 200 answer for a journal is not a whole PDF, or None. The legislature's site
    answers some journal requests with a 200 bot-check page of HTML instead of the file or its
    404 (decision 0542); a file cut short has no %%EOF at its end."""
    if b"%PDF-" not in body[:PDF_HEAD]:
        return f"not a PDF: {media_type or 'no media type'}, {len(body)} bytes"
    if b"%%EOF" not in body[-PDF_TAIL:]:
        return f"PDF cut short: no %%EOF in its last {PDF_TAIL} bytes ({len(body)} bytes)"
    return None


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)

    # --- Session Daily and bills ------------------------------------------------------------

    def days(self) -> list[date]:
        """Today, and the last day read once more when it is an earlier day of this week."""
        out = [self.today]
        last = date.fromisoformat(self.state.day) if self.state.day else None
        if last is not None and self.today - LATE_LINES <= last < self.today:
            out.insert(0, last)
        return out

    def bills(self) -> None:
        state = self.state
        lines: dict[str, list[str]] = {}  # bill name -> digests of its lines, on every day read
        seen: dict[str, list[str]] = {}
        wanted: dict[str, BillName] = {}
        for day in self.days():
            part = fast.get_part(self.client, "session_daily", session_daily_url(day, state.ga))
            self.sink(RawObject(RawRef(SOURCE, f"{state.ga}/daily/{day}", {}), (part,)))
            entries, skipped = parse_session_daily(part.body)
            self.counts["skipped_lines"] += len(skipped)
            held = set(state.seen.get(day.isoformat(), []))
            seen[day.isoformat()] = []
            for entry in entries:
                digest = entry.digest(day)
                lines.setdefault(entry.bill.name, []).append(digest)
                seen[day.isoformat()].append(digest)
                if digest not in held:
                    wanted[entry.bill.name] = entry.bill
        self.counts["lines"] = sum(len(v) for v in seen.values())
        self.counts["bills_with_new_lines"] = len(wanted)
        for name in state.retry:
            wanted.setdefault(name, bill_name(name))
        adapter = IowaAdapter(self.client, state.ga)
        failed = self.commit(adapter, self.kind, wanted.values())
        for name in wanted:
            if name not in failed:
                state.retry.pop(name, None)
        for name in failed:
            state.retry[name] = state.retry.get(name, 0) + 1
            if state.retry[name] >= MAX_ATTEMPTS:
                state.retry.pop(name)
                self.errors.append({"ref": name, "error": f"gave up after {MAX_ATTEMPTS} runs"})
        # A failed bill's lines stay new, so the next run fetches it again.
        dropped = {d for name in failed for d in lines.get(name, [])}
        state.seen = {
            day: sorted(set(d for d in digests if d not in dropped))
            for day, digests in seen.items()
            if day == self.today.isoformat()
        }
        state.day = self.today.isoformat()

    def commit(self, adapter: IowaAdapter, kind: RunKind, bills: Iterable[BillName]) -> set[str]:
        """Fetch, store, parse, and commit these bills. Returns the names that failed."""
        refs = [adapter.ref(b) for b in sorted(bills, key=lambda b: (b.bill_type, b.number))]
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["skipped"] += len(adapter.skipped)
        self.errors.extend(result.errors)
        return {e["ref"].split("/", 1)[1] for e in result.errors}

    # --- journals ---------------------------------------------------------------------------

    def journals_due(self) -> bool:
        at = self.state.journals_at
        return at is None or self.now - datetime.fromisoformat(at) >= JOURNAL_EVERY

    def journals(self) -> None:
        state = self.state
        if not self.journals_due():
            return
        kept: dict[str, str] = {}
        retry: dict[str, dict[str, Any]] = {}
        for back in range(JOURNAL_DAYS):
            day = self.today - timedelta(days=back)
            for chamber in (LOWER, UPPER):
                url = journal_url(chamber, day)
                failed = self.journal(url, chamber, day, kept)
                if failed is not None:
                    retry[url] = self.journal_failed(url, chamber, day, *failed)
        # A day that leaves the three-day window takes its entries with it.
        state.journals = kept
        state.journal_retry = retry
        state.journals_at = self.now.isoformat()
        self.counts["journal_retry"] = len(retry)

    def journal(
        self, url: str, chamber: str, day: date, kept: dict[str, str]
    ) -> tuple[str, str | None] | None:
        """Read one journal. Returns None when it is done (read, unchanged, or not posted), else
        why it could not be read and the SHA-256 of the unreadable body (None for a fetch
        error). The SHA of a journal that could not be read is never recorded as done."""
        state = self.state
        try:
            # A body cut short against its Content-Length raises here (http.client's
            # IncompleteRead): a fetch error, so nothing is stored or parsed.
            resp = self.client.get(url)
        except Exception as e:
            if url in state.journals:
                kept[url] = state.journals[url]
            return f"{type(e).__name__}: {e}", None
        if resp.status == 404:
            return None
        if resp.status != 200:
            if url in state.journals:
                kept[url] = state.journals[url]
            return f"HTTP {resp.status}", None
        sha = _sha(resp.body)
        if state.journals.get(url) == sha:
            kept[url] = sha
            self.counts["journals_unchanged"] += 1
            return None
        last = state.journal_retry.get(url) or {}
        if last.get("sha") == sha:
            # The same unreadable bytes as last pass: stored then, so neither stored nor parsed.
            if url in state.journals:
                kept[url] = state.journals[url]
            return str(last.get("error") or "unreadable"), sha
        complete, error = self.write_journal(fast.part_of("journal", resp), chamber, day)
        if error is None:
            if complete:
                kept[url] = sha
            return None
        if url in state.journals:
            kept[url] = state.journals[url]
        return error, sha

    def journal_failed(
        self, url: str, chamber: str, day: date, error: str, sha: str | None
    ) -> dict[str, Any]:
        """Count one more pass this journal could not be read. Each failure is a run error
        until JOURNAL_ATTEMPTS in a row; the last of those says the runner gives up reporting
        it. After that it is still read on every pass, so a good copy is written when it
        appears, but its failures are only counted (`journals_given_up`)."""
        attempts = int((self.state.journal_retry.get(url) or {}).get("attempts", 0)) + 1
        ref = journal_ref(chamber, day)
        if attempts < JOURNAL_ATTEMPTS:
            self.errors.append(
                {
                    "ref": ref,
                    "error": f"{error} (attempt {attempts} of {JOURNAL_ATTEMPTS}, read again"
                    " next pass)",
                }
            )
        elif attempts == JOURNAL_ATTEMPTS:
            self.errors.append(
                {
                    "ref": ref,
                    "error": f"{error} (gave up after {JOURNAL_ATTEMPTS} passes; checked"
                    " quietly until the day leaves the window)",
                }
            )
        else:
            self.counts["journals_given_up"] += 1
        return {"attempts": attempts, "error": error, "sha": sha}

    def write_journal(self, part: Any, chamber: str, day: date) -> tuple[bool, str | None]:
        """Store one journal raw (rule 3), then write its roll calls bill by bill. Returns
        whether every roll call was written, and why the journal could not be read (None when
        it was). A journal read whole whose roll calls wait for a bill is (False, None): read
        again next pass, but not a failure."""
        ga = general_assembly(day)
        ref = RawRef(JOURNAL_SOURCE, journal_ref(chamber, day), {})
        ids = self.sink(RawObject(ref, (part,)))
        problem = pdf_problem(part.body, part.media_type)
        if problem is not None:
            return False, problem
        try:
            roll_calls = parse_journal(part.body, chamber, day)
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        self.counts["journals_read"] += 1
        by_bill: dict[BillName, list[Any]] = {}
        complete = True
        for rc in roll_calls:
            by_bill.setdefault(rc.bill, []).append(rc)
            if rc.count_failed:
                self.counts["roll_calls_count_failed"] += 1
                self.errors.append(
                    {"ref": rc.source_key, "error": "names do not add up to the printed counts"}
                )
        for bill, calls in by_bill.items():
            done = commit_bill_votes(
                self.conn,
                [vote_snap(rc) for rc in calls],
                source=JOURNAL_SOURCE,
                jurisdiction_id=IA,
                session_identifier=session_identifier(ga),
                bill_type=bill.bill_type,
                base_number=bill.number,
                run_id=self.run_id,
                run_kind=self.kind,
                raw_object_id=ids.get("journal"),
            )
            if done is None:
                # The bill is not stored yet (Open States or Session Daily brings it later):
                # read this journal again on the next pass instead of marking it read.
                self.counts["roll_calls_no_bill"] += len(calls)
                complete = False
                continue
            self.counts["roll_calls"] += len(calls)
            self.counts["events"] += done.recorded
        return complete, None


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
    cursor = load_cursor(conn, SOURCE, IA).value
    state = State.load(cursor)
    session = fast.in_session(conn, IA, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("ia-legis"),
    ):
        return None
    ga = general_assembly(today)
    if state.ga != ga:
        # A new General Assembly numbers its bills afresh: nothing seen carries over.
        state.ga, state.day, state.seen, state.retry = ga, None, {}, {}
    kind: RunKind = "live" if cursor else "backfill"
    ensure_ia(conn, session_identifier(ga))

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
        ctx.bills()
        ctx.journals()
        state.checked_at = now.isoformat()
        save_cursor(conn, SOURCE, IA, state.cursor())
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=IA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


class SessionDailyProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of today's Session
    Daily fragment, the change list the live run reads first. The General Assembly comes from
    the adapter's own helper (decision 0678); a new local day's fragment is a change even before
    it lists a line, and the run then reads the last day again as well."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.day: date | None = None

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        url = session_daily_url(today, general_assembly(today))
        if self.day is None:
            self.day = today
            self.state.check(client, url)  # the start run just read it: a baseline
            return False
        changed = today != self.day
        self.day = today
        return self.state.changed(client, [url]) or changed


def run_all(conn: Any, client: Any, store: RawStore) -> RunResult | None:
    """The bill run, then the hearing step at the same pace. A hearing failure is reported
    without disturbing the bills that already committed (decision 0563)."""
    first = not bool(load_cursor(conn, SOURCE, IA).value)
    result = run_live(conn, client, store)
    if result is not None:
        try:
            hearings.run_live(conn, client, store, live=not first)
        except Exception as e:  # noqa: BLE001 - the bill run is already committed
            print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
    return result


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ia_legis.live",
        run=run_all,
        probe=SessionDailyProbe(),
        jurisdiction_id=IA,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
