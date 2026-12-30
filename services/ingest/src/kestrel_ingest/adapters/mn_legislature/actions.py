"""The Minnesota bill action runner (K-130, decision 0239).

    python -m kestrel_ingest.adapters.mn_legislature.actions

Cron starts it every 15 minutes under `flock -n`. In session it runs at every start; out of
session at the idle pace, also 15 minutes (decision 0478). It owns Minnesota's bills
(`fast.registry`, so Open States only fills what it lacks) and reads them from the Revisor's
Bill Status API (`revisor`). The roll call reader beside it (`live`, decision 0097) keeps the
votes.

* **Backfill.** For each Minnesota session of the current biennium that core holds and this
  runner has not read, a backfill run (no events, no deliveries: rule 5) reads every bill core
  holds for it, then probes the numbers above the highest until `MISS_RUN` in a row are
  missing. Progress is saved every `CHUNK` bills, so a stopped backfill resumes. It ends by
  marking the journals already listed as read, except those of its own first day.
* **Live run** (K-276, decision 0354). The API has no change list and no validators, so each
  bill checked costs one request; the run picks which bills to check:
  - One conditional GET of each journal index (House HTML, Senate PDF list). A new journal, or
    one listed in the last `RECENT_DAYS` days whose bytes changed, is stored raw and read for
    the bills it names. Each named bill is read now and again `PENDING_AFTER` the journal,
    because the Revisor may post a bill's status a little after its journal.
  - Up to `RETRY_PER_RUN` failed bills, fewest attempts first, each dropped after
    `MAX_ATTEMPTS`. A bill that failed in a backfill is written as a backfill when it commits.
  - `HOT_PER_RUN` bills from a rotation through the bills core shows acting in the last
    `HOT_DAYS` days (one query): the bills that move again during the day, before any
    journal names them.
  - A sweep through every other known bill, sized so it comes around once a `SWEEP_CYCLE`
    (between `SWEEP_MIN` and `SWEEP_MAX` a run), so a change no journal names is still caught.
    Out of session the day's sweep start sweeps `ROTATION_IDLE` bills.

Between sessions (K-420, decision 0478) an idle start is the cheap check: the two journal
indexes (the Senate list answers 304 when unchanged; the House index sends no validators, so
it is stored and parsed only when its SHA-256 differs from the cursor's `index_sha`), any
recent journal that changed, and the bills a new journal names, with their `PENDING_AFTER`
re-reads. The retries, the hot rotation and the `ROTATION_IDLE` sweep run on the first live
start of each Central day only (`swept_on`). In session nothing changes.

A bill's XML is stored raw (rule 3) and committed only when its bytes differ from the last
ones committed; an unchanged bill writes nothing (rule 4). A bill core already holds from
another source and this runner has never written is written as a backfill the first time: its
history was announced by that source.
"""

from __future__ import annotations

import hashlib
import math
import sys
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.mn_legislature.parse import (
    JOURNAL_LIST_URL,
    BillRef,
    parse_journal_list,
)
from kestrel_ingest.adapters.mn_legislature.revisor import (
    HOUSE_JOURNALS_URL,
    MN,
    SOURCE,
    TZ,
    RevisorSession,
    bill_key,
    bill_url,
    house_journal_bills,
    is_bill,
    parse_bill,
    parse_bill_key,
    parse_house_journals,
    revisor_session,
    senate_journal_bills,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.mn_legislature.actions"
MISS_RUN = 15  # missing numbers in a row that end a backfill's probe
CHUNK = 50  # bills between saved backfill progress
RECENT_DAYS = 3  # a journal this recent is read again when its bytes change
PENDING_AFTER = (timedelta(minutes=30), timedelta(hours=2), timedelta(hours=6))  # re-reads
HOT_DAYS = 2  # a bill core shows acting this recently is in the hot rotation
HOT_PER_RUN = 25  # hot bills per run
SWEEP_CYCLE = timedelta(hours=24)  # the sweep comes around every known bill this often
SWEEP_MIN = 5  # sweep bills per run in session, at least
SWEEP_MAX = 40  # and at most
ROTATION_IDLE = 600  # bills swept on the first live start of each day out of session
RETRY_PER_RUN = 5  # failed bills retried per run
MAX_ATTEMPTS = 12  # tries before a failed bill is reported and dropped


def current_sessions(conn: Any, today: date) -> list[RevisorSession]:
    """Minnesota sessions core holds for the current biennium (from January of its odd year),
    regular first."""
    start = today.year if today.year % 2 else today.year - 1
    cur = conn.cursor()
    cur.execute("select identifier from core.sessions where jurisdiction_id = %s", (MN,))
    found = [revisor_session(str(r[0])) for r in cur.fetchall()]
    conn.commit()
    keep = [s for s in found if s is not None and s.legislature == (start - 1837) // 2]
    return sorted(keep, key=lambda s: (s.kind, s.identifier))


def _core_bills(conn: Any, session: str) -> dict[str, int | None]:
    """The session's HF and SF bills core holds, with the year each was introduced."""
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type, b.base_number, extract(year from b.introduced_on)::int"
        " from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type in ('HF', 'SF')",
        (MN, session),
    )
    out = {f"{t} {n}": y for t, n, y in cur.fetchall()}
    conn.commit()
    return out


def _adopted(conn: Any, snap: BillSnapshot) -> bool:
    """Core holds the bill from another source, and this runner has never written it."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s and not exists (select 1 from core.bill_source_ids i"
        " where i.bill_id = b.id and i.source = %s))",
        (MN, snap.session_identifier, snap.bill_type, snap.base_number, SOURCE),
    )
    found = bool(cur.fetchone()[0])
    conn.commit()
    return found


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:16]


@dataclass
class _Prefetched:
    """The runner's adapter for `run_refs`: each ref's bill was fetched already (to compare its
    bytes with the last commit), so `fetch` hands back that payload."""

    sessions: dict[str, RevisorSession]
    raws: dict[str, RawObject] = field(default_factory=dict)
    name: str = SOURCE
    jurisdictions: list[str] = field(default_factory=lambda: [MN])
    raw_sink: Any = None
    skipped: list[str] = field(default_factory=list)

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        return self.raws[ref.key]

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        session = self.sessions[raw.ref.key.partition("/")[0]]
        return [parse_bill(raw.part("legislation").body, session)]


@dataclass
class _Work:
    ctx: RunContext
    sessions: dict[str, RevisorSession]
    state: dict[str, Any]
    now: datetime

    def bills(self, session: str) -> dict[str, Any]:
        """Per bill key, [the year it is filed under (None: missing), the sha committed]."""
        held: dict[str, Any] = self.state.setdefault("sessions", {}).setdefault(session, {})
        out: dict[str, Any] = held.setdefault("bills", {})
        return out

    def save(self) -> None:
        save_cursor(self.ctx.conn, SOURCE, MN, Cursor(self.state))
        self.ctx.conn.commit()

    # --- bills ---------------------------------------------------------------------------------

    def fetch_bill(
        self, session: RevisorSession, bill: BillRef, hint: int | None
    ) -> tuple[int, RawPart] | None:
        """The bill's XML and the year it is filed under, trying the known year first. None
        when no year of the session has it."""
        held = self.bills(session.identifier).get(bill_key(bill))
        known = held[0] if held else None
        years = [y for y in (known, hint) if y in session.years]
        years += [y for y in session.years if y not in years]
        for year in years:
            part = fast.part_of("legislation", self.ctx.client.get(bill_url(session, year, bill)))
            if is_bill(part.http_status, part.body):
                return year, part
            if part.http_status not in (404, 500):
                raise FetchFailed(f"{part.url}: HTTP {part.http_status}")
        return None

    def read(self, wanted: Iterable[tuple[str, BillRef, int | None]], kind: RunKind) -> int:
        """Fetch each bill, and commit those whose bytes changed. Returns how many were
        missing."""
        adapter = _Prefetched(self.sessions)
        refs: list[RawRef] = []
        shas: dict[str, tuple[str, str, int, str]] = {}
        hints: dict[str, int | None] = {}
        done: set[str] = set()
        missing = 0
        for session_id, bill, hint in wanted:
            session = self.sessions[session_id]
            key = bill_key(bill)
            ref_key = f"{session_id}/{key}"
            if ref_key in done:
                continue
            done.add(ref_key)
            hints[ref_key] = hint
            try:
                found = self.fetch_bill(session, bill, hint)
            except Exception as e:  # one bill must not stop the run
                self.ctx.errors.append({"ref": ref_key, "error": f"{type(e).__name__}: {e}"})
                self.failed(ref_key, kind, hint)
                continue
            held = self.bills(session_id)
            if found is None:
                self.retry().pop(ref_key, None)
                missing += 1
                self.ctx.counts["missing"] += 1
                if key in held and held[key][0] is not None:
                    self.ctx.errors.append({"ref": ref_key, "error": "no longer served"})
                else:
                    held[key] = [None, None]
                continue
            year, part = found
            sha = _sha(part.body)
            if key in held and held[key] == [year, sha]:
                self.ctx.counts["unchanged"] += 1
                self.retry().pop(ref_key, None)
                continue
            adapter.raws[ref_key] = RawObject(RawRef(SOURCE, ref_key), (part,))
            refs.append(RawRef(SOURCE, ref_key))
            shas[ref_key] = (session_id, key, year, sha)
        if refs:
            retry = self.retry()

            def kind_of(snap: BillSnapshot) -> RunKind:
                """History stays silent (rule 5): in a backfill, for a bill that failed in
                one, and for a bill another source announced."""
                ref = f"{snap.session_identifier}/{snap.identifier}"
                if kind == "backfill" or retry.get(ref, {}).get("backfill"):
                    return "backfill"
                return "backfill" if _adopted(self.ctx.conn, snap) else kind

            result = run_refs(
                self.ctx.conn,
                adapter,
                self.ctx.store,
                self.ctx.run_id,
                kind,
                refs,
                timezone=TZ,
                kind_of=kind_of,
            )
            failed = {e["ref"] for e in result.errors}
            self.ctx.errors.extend(result.errors)
            for name in ("fetched", "changed", "unchanged", "events"):
                self.ctx.counts[name] += result.counts[name]
            for ref_key, (session_id, key, year, sha) in shas.items():
                if ref_key in failed:
                    self.failed(ref_key, kind, hints[ref_key] or year)
                else:
                    self.bills(session_id)[key] = [year, sha]
                    self.retry().pop(ref_key, None)
        return missing

    # --- retries -------------------------------------------------------------------------------

    def retry(self) -> dict[str, Any]:
        """Per failed bill ('2025-2026/HF 10'): its attempts, whether it failed in a backfill,
        and the year to try first."""
        out: dict[str, Any] = self.state.setdefault("retry", {})
        return out

    def failed(self, ref_key: str, kind: RunKind, year: int | None) -> None:
        entry = self.retry().get(ref_key, {})
        attempts = int(entry.get("attempts", 0)) + 1
        if attempts >= MAX_ATTEMPTS:
            self.retry().pop(ref_key, None)
            self.ctx.errors.append({"ref": ref_key, "error": f"gave up after {attempts} tries"})
            return
        self.retry()[ref_key] = {
            "attempts": attempts,
            "backfill": bool(entry.get("backfill")) or kind == "backfill",
            "year": year,
        }

    def due_retries(self) -> list[tuple[str, BillRef, int | None]]:
        """Up to `RETRY_PER_RUN` failed bills, fewest attempts first, then by bill."""
        retry = self.retry()
        for ref_key in [r for r in retry if r.partition("/")[0] not in self.sessions]:
            retry.pop(ref_key)
        order = sorted(retry, key=lambda r: (int(retry[r].get("attempts", 0)), _order(r)))
        picked = order[:RETRY_PER_RUN]
        self.ctx.counts["retried"] += len(picked)
        self.ctx.counts["retries_waiting"] += len(order) - len(picked)
        out: list[tuple[str, BillRef, int | None]] = []
        for ref_key in picked:
            session, _, key = ref_key.partition("/")
            out.append((session, parse_bill_key(key), retry[ref_key].get("year")))
        return out

    # --- backfill ------------------------------------------------------------------------------

    def backfill(self, session: RevisorSession) -> None:
        """Every bill core holds for the session, then the numbers above the highest of each
        kind until `MISS_RUN` in a row are missing."""
        held = self.bills(session.identifier)
        progress: dict[str, Any] = self.state.setdefault("backfill", {}).setdefault(
            session.identifier, {"started": self.now.isoformat()}
        )
        core = _core_bills(self.ctx.conn, session.identifier)
        # A bill that failed waits in `retry` for the live runs, so the backfill moves on.
        retry = self.retry()
        todo = sorted(
            (k for k in core if k not in held and f"{session.identifier}/{k}" not in retry),
            key=lambda k: (k[:2], int(k.split()[1])),
        )
        for i in range(0, len(todo), CHUNK):
            chunk = todo[i : i + CHUNK]
            self.read(((session.identifier, parse_bill_key(k), core[k]) for k in chunk), "backfill")
            self.save()
        for kind in ("HF", "SF"):
            numbers = [int(k.split()[1]) for k in held if k.startswith(kind)]
            n = int(progress.get(f"probe_{kind}", max(numbers, default=0)))
            misses = 0
            while misses < MISS_RUN:
                n += 1
                gone = self.read([(session.identifier, BillRef(kind, n), None)], "backfill")
                misses = misses + 1 if gone else 0
                progress[f"probe_{kind}"] = n
                if n % CHUNK == 0:
                    self.save()
        progress["done"] = True
        self.save()

    def mark_journals_read(self, started: date) -> None:
        """The journals listed now are history, except those from the backfill's first day on:
        the first live run reads those."""
        seen: dict[str, Any] = self.state.setdefault("journals", {})
        for chamber, url, session, day in self.list_journals(force=True):
            if url in seen:
                continue
            seen[url] = {"chamber": chamber, "session": session, "day": day.isoformat()}
            if day < started:
                seen[url]["read"] = self.now.isoformat()

    # --- journals ------------------------------------------------------------------------------

    def list_journals(self, *, force: bool = False) -> list[tuple[str, str, str, date]]:
        """(chamber, url, session, day) of every journal on the two indexes, when an index
        changed (or with `force`); else []. Each index is stored raw when it changed. An index
        sent with no validators (the House's) is compared by SHA-256 with `index_sha`; between
        sessions the same bytes are not stored or parsed again (K-420)."""
        validators: dict[str, dict[str, str]] = self.state.setdefault("validators", {})
        shas: dict[str, str] = self.state.setdefault("index_sha", {})
        out: list[tuple[str, str, str, date]] = []
        for chamber, url in (("house", HOUSE_JOURNALS_URL), ("senate", JOURNAL_LIST_URL)):
            held = {} if force else validators
            part = fast.fetch_if_changed(self.ctx.client, "list", url, held)
            if force:
                validators.update(held)
            if part is None:
                self.ctx.counts["lists_unchanged"] += 1
                continue
            sha = hashlib.sha256(part.body).hexdigest()
            same = shas.get(url) == sha
            shas[url] = sha
            if same and not force and not self.ctx.session:
                self.ctx.counts["lists_unchanged"] += 1
                continue
            self.ctx.sink(RawObject(RawRef(SOURCE, f"{chamber}/journals"), (part,)))
            if chamber == "house":
                for j in parse_house_journals(part.body):
                    if j.session in self.sessions:
                        out.append((chamber, j.url, j.session, j.day))
            else:
                for s in parse_journal_list(part.body):
                    if s.session in self.sessions:
                        out.append((chamber, s.url, s.session, s.day))
        return out

    def journals(self) -> None:
        """Read each new journal, and each recent one whose bytes changed, for its bills."""
        seen: dict[str, Any] = self.state.setdefault("journals", {})
        for chamber, url, session, day in self.list_journals():
            seen.setdefault(url, {"chamber": chamber, "session": session, "day": day.isoformat()})
        validators: dict[str, dict[str, str]] = self.state.setdefault("validators", {})
        recent = (self.ctx.today - timedelta(days=RECENT_DAYS)).isoformat()
        pending: dict[str, Any] = self.state.setdefault("pending", {})
        for url, entry in sorted(seen.items(), key=lambda kv: kv[1]["day"]):
            if entry.get("read") and entry["day"] < recent:
                validators.pop(url, None)
                continue
            if entry.get("read") and url not in validators:
                continue  # marked as history by the backfill, never fetched: not read again
            if entry["session"] not in self.sessions:
                continue
            try:
                part = fast.fetch_if_changed(self.ctx.client, "journal", url, validators)
            except Exception as e:
                self.ctx.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
                continue
            if part is None:
                continue
            stem = url.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            self.ctx.sink(RawObject(RawRef(SOURCE, f"{entry['chamber']}/{stem}"), (part,)))
            try:
                named = (
                    house_journal_bills(part.body)
                    if entry["chamber"] == "house"
                    else senate_journal_bills(part.body)
                )
            except Exception as e:
                self.ctx.errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
                validators.pop(url, None)  # read it again next run
                continue
            entry["read"] = self.now.isoformat()
            self.ctx.counts["journals_read"] += 1
            year = date.fromisoformat(entry["day"]).year
            for bill in named:
                pending[f"{entry['session']}/{bill_key(bill)}"] = {
                    "at": self.now.isoformat(),
                    "step": 0,
                    "next": self.now.isoformat(),
                    "year": year,
                }
            self.ctx.counts["journal_bills"] += len(named)

    def due_pending(self) -> list[tuple[str, BillRef, int | None]]:
        """The journal-named bills due: read when the journal is read, then once at each of
        `PENDING_AFTER` after it."""
        pending: dict[str, Any] = self.state.setdefault("pending", {})
        now = self.now.isoformat()
        out: list[tuple[str, BillRef, int | None]] = []
        for ref_key, entry in sorted(pending.items()):
            session, _, key = ref_key.partition("/")
            if session not in self.sessions:
                pending.pop(ref_key)
                continue
            if entry["next"] > now:
                continue
            out.append((session, parse_bill_key(key), entry.get("year")))
            # A cursor from before K-276 kept `until`, six hours after the journal.
            at = datetime.fromisoformat(
                entry.get("at")
                or (datetime.fromisoformat(entry["until"]) - PENDING_AFTER[-1]).isoformat()
            )
            step = int(entry.get("step", 0)) + 1
            if step > len(PENDING_AFTER):
                pending.pop(ref_key)
                continue
            entry.update(at=at.isoformat(), step=step)
            entry["next"] = (at + PENDING_AFTER[step - 1]).isoformat()
            entry.pop("until", None)
        return out

    def hot_bills(self) -> set[str]:
        """The known bills core shows acting from `HOT_DAYS` days ago through today, in one
        query. A later date (an effective date ahead) does not count."""
        cur = self.ctx.conn.cursor()
        cur.execute(
            "select s.identifier, b.bill_type, b.base_number from core.bills b"
            " join core.sessions s on s.id = b.session_id"
            " where s.jurisdiction_id = %s and s.identifier = any(%s)"
            " and b.bill_type in ('HF', 'SF') and b.last_action_on between %s and %s",
            (
                MN,
                sorted(self.sessions),
                self.ctx.today - timedelta(days=HOT_DAYS),
                self.ctx.today,
            ),
        )
        rows = cur.fetchall()
        self.ctx.conn.commit()
        out: set[str] = set()
        for session, kind, number in rows:
            key = f"{kind} {int(number)}"
            held = self.bills(str(session)).get(key)
            if held and held[0] is not None:
                out.add(f"{session}/{key}")
        return out

    def known(self) -> list[str]:
        """Every bill the API serves, as '2025-2026/HF 10', in rotation order."""
        every = [f"{s}/{k}" for s in self.sessions for k, held in self.bills(s).items() if held[0]]
        return sorted(every, key=_order)

    def rotation(
        self, refs: list[str], size: int, field: str
    ) -> list[tuple[str, BillRef, int | None]]:
        """The next `size` of `refs` (in rotation order) after the one the cursor's `field`
        names, wrapping round."""
        if not refs or size <= 0:
            return []
        after = self.state.get(field)
        start = bisect_right([_order(r) for r in refs], _order(after)) if after else 0
        picked = [refs[(start + i) % len(refs)] for i in range(min(size, len(refs)))]
        self.state[field] = picked[-1]
        out: list[tuple[str, BillRef, int | None]] = []
        for ref_key in picked:
            session, _, key = ref_key.partition("/")
            out.append((session, parse_bill_key(key), None))
        return out

    def sweep_size(self, bills: int) -> int:
        """Enough bills a run that the sweep comes round every `SWEEP_CYCLE` at the time since
        the last run, between `SWEEP_MIN` and `SWEEP_MAX`."""
        checked = self.state.get("checked_at")
        since = self.now - datetime.fromisoformat(checked) if checked else SWEEP_CYCLE
        share = math.ceil(bills * max(since, timedelta(0)) / SWEEP_CYCLE)
        return max(SWEEP_MIN, min(SWEEP_MAX, share))

    def sweep_due(self, *, session: bool, sweep: int | None) -> bool:
        """In session, or with a sweep size set (tests), every live run sweeps. Between
        sessions only the first live start of each Central day does (K-420, `swept_on`)."""
        return (
            session or sweep is not None or self.state.get("swept_on") != self.ctx.today.isoformat()
        )

    def live(self, *, session: bool, hot: int | None, sweep: int | None) -> None:
        """The live run: the journals, then the bills to check (module docstring)."""
        counts = self.ctx.counts
        self.journals()
        if not self.sweep_due(session=session, sweep=sweep):
            # Between sessions, an idle start other than the day's first is the cheap check
            # (K-420): the journals and the bills they name. The rest waits for the sweep.
            pending = self.due_pending()
            counts["pending_read"] += len(pending)
            counts["retries_waiting"] += len(self.retry())
            self.read(pending, "live")
            return
        if not session and sweep is None:
            self.state["swept_on"] = self.ctx.today.isoformat()
        wanted = self.due_retries()
        pending = self.due_pending()
        counts["pending_read"] += len(pending)
        wanted += pending
        taken = {f"{s}/{bill_key(b)}" for s, b, _ in wanted}
        hot_set = self.hot_bills()
        picked = self.rotation(
            sorted(hot_set - taken, key=_order), HOT_PER_RUN if hot is None else hot, "hot_after"
        )
        counts["hot_read"] += len(picked)
        wanted += picked
        cold = [r for r in self.known() if r not in hot_set and r not in taken]
        if sweep is None:
            sweep = self.sweep_size(len(cold)) if session else ROTATION_IDLE
        picked = self.rotation(cold, sweep, "swept")
        counts["swept"] += len(picked)
        wanted += picked
        self.state.pop("rotation", None)  # the index the rotation kept before K-276
        self.read(wanted, "live")


def _order(ref_key: str) -> tuple[str, str, int]:
    """'2025-2026/HF 10' -> ('2025-2026', 'HF', 10): bills in number order."""
    session, _, key = ref_key.partition("/")
    kind, _, number = key.partition(" ")
    return (session, kind, int(number))


def _backfill_open(state: dict[str, Any], sessions: list[RevisorSession]) -> bool:
    done = state.get("backfill", {})
    return any(not done.get(s.identifier, {}).get("done") for s in sessions)


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    hot: int | None = None,
    sweep: int | None = None,
) -> RunResult | None:
    """One start. `hot` and `sweep` set a live run's hot and sweep sizes (tests)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    sessions = current_sessions(conn, today)
    if not sessions:
        return None
    state: dict[str, Any] = dict(load_cursor(conn, SOURCE, MN).value)
    session = fast.in_session(conn, MN, today)
    backfill = _backfill_open(state, sessions)
    due = fast.is_due(
        has_cursor=bool(state),
        backfill_open=backfill,
        checked_at=state.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("mn-revisor"),
    )
    if not due:
        return None
    kind: RunKind = "backfill" if backfill else "live"
    by_id = {s.identifier: s for s in sessions}

    def work(ctx: RunContext) -> None:
        w = _Work(ctx, by_id, state, now)
        if kind == "backfill":
            for s in sessions:
                if not state.get("backfill", {}).get(s.identifier, {}).get("done"):
                    w.backfill(s)
            starts = [
                datetime.fromisoformat(v["started"]).astimezone(UTC)
                for v in state["backfill"].values()
            ]
            w.mark_journals_read(fast.local_today(min(starts), TZ))
        else:
            w.live(session=session, hot=hot, sweep=sweep)
        state["checked_at"] = now.isoformat()
        w.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=MN,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


class JournalsProbe:
    """The cheap check of poll mode (K-762, decision 0726): the two journal indexes the live run
    reads first, with their validators and SHA-256 kept in memory. The Senate list sends an ETag
    and Last-Modified; the House index sends none, so its bytes are compared by SHA-256. A new
    journal, or a recent one whose bytes moved, turns the probe."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()

    def __call__(self, client: Any) -> bool:
        return self.state.changed(client, [HOUSE_JOURNALS_URL, JOURNAL_LIST_URL])


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: run_live(conn, client, store),
        probe=JournalsProbe(),
        jurisdiction_id=MN,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
