"""The shared layer of the state lobbying loaders (K-959, decision 0861).

A state is a `State`: an id, a list of slices (a fiscal or calendar year), and `read`, which
fetches one slice (every page stored raw first, rule 3) and returns a digest of what it got and a
builder of `Report` rows. Everything else is here: which years to load, the org match, the writes
(only changed rows, rule 4), removed rows, bill links, and the run log.

A slice whose bytes equal last run's is not parsed and reads no row. Otherwise the slice's stored
hashes are read once and only the rows that differ are written, in short batches. A saved digest
says that the stored rows and bill links equal those bytes, so it is cleared, with the slice's
conditional headers, before the slice's first changed batch commits, and saved again only with the
bill links. A stopped run therefore repeats the slices it changed; the writes are idempotent. Only a
scheduled run records events (K-1098, decision 0956: `alerts`).

A stored row that a complete read lacks is only noted, in the slice's cursor entry, and is removed
when a complete read at least REMOVE_AFTER later lacks it too (decision 0908). An unchanged source
is such a read. A row whose filing this read rewrote is replaced at once.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import Any, Protocol

from kestrel_ingest.backfill.rawstore import RawStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.orgs import OrgMatcher
from kestrel_ingest.lobbying.states import alerts
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SESSIONS_KEPT = 5  # the current legislative session and the four before it
BATCH = 500
VALIDATORS = ("etag", "modified")  # a slice's conditional headers, in its cursor entry
REMOVE_AFTER = timedelta(hours=20)  # between the first read that lacks a row and its removal
# In a slice's cursor entry, the live rows its reads lack: {time of the first such read: [keys]}.
# HELD are those `Slice.keep` held back at the last read, which an unchanged source says nothing of.
MISSED, HELD = "missed", "held"
ROLLUP_OWED = "rollup_owed"  # the loader's cursor: rows or links written, not yet rolled up
Notes = dict[str, str]  # source key to the time of the first complete read that lacked it


@dataclass
class Report:
    """One filer, client and period: the shape of a core.lobby_reports row."""

    source_key: str
    filer_state_id: str
    lobbyist_name: str
    client_name_raw: str
    period_start: date
    period_end: date
    source_url: str
    client_state_id: str | None = None
    compensation: Decimal | None = None
    compensation_low: Decimal | None = None
    compensation_high: Decimal | None = None
    expenses: Decimal | None = None
    own_funds: bool = False
    passed_through: bool = False  # pay from a lobbying firm, already in that firm's client income
    # One per bill and position; a source that states no position (California) leaves both keys out.
    positions: list[dict[str, Any]] = field(default_factory=list)
    bills: set[str] = field(default_factory=set)  # every bill number as written
    raw_id: int = 0
    # Bills as written whose entry this read cannot vouch for: never news. Not stored.
    unsure: set[str] = field(default_factory=set)

    def row(self, abbr: str) -> dict[str, Any]:
        out = asdict(self)
        raw_id, bills = out.pop("raw_id"), out.pop("bills")
        del out["unsure"]
        out["positions"] = sorted(
            out["positions"],
            key=lambda p: tuple(
                p.get(k, "") for k in ("session", "type", "number", "position", "as_written")
            ),
        )
        out["bill_numbers"] = sorted({p["number"] for p in out["positions"]})
        out["bills_as_written"] = sorted(bills)
        out["filer_key"] = f"{abbr}-{self.filer_state_id}"
        out["hash"] = hashlib.sha256(
            json.dumps(out, sort_keys=True, default=str).encode()
        ).hexdigest()
        out["raw_object_id"] = raw_id
        return out


class Client(Protocol):
    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        accept_gzip: bool = False,
    ) -> Response: ...


@dataclass
class Fetched:
    body: bytes  # decompressed
    raw_id: int
    status: int
    etag: str | None
    last_modified: str | None


class SourceError(Exception):
    """A page that cannot be used: the slice is left as it was and read again next run."""


class Fetcher:
    """GET, store the answer raw, commit, then hand it to the parser (rule 3)."""

    def __init__(self, conn: Any, run: Run, client: Client, store: RawStore, source: str) -> None:
        self.conn, self.run, self.client, self.store, self.source = conn, run, client, store, source
        # The source said that the slice being read is what the last read of it gave. Set by a 304;
        # a loader that learns it another way sets it before its `read` returns None.
        self.unchanged = False

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None,
        ok: tuple[int, ...] = (200,),
    ) -> Fetched:  # fmt: skip
        conditional = etag is not None or last_modified is not None
        resp = self.client.get(
            url, etag=etag, last_modified=last_modified, accept_gzip=not conditional
        )
        self.run.counts["requests"] += 1
        self.unchanged = resp.status == 304 and conditional
        if self.unchanged:
            return Fetched(b"", 0, 304, resp.etag, resp.last_modified)
        raw = record_raw(
            self.conn, self.store, self.run.id, self.source, url, resp.body, resp.status,
            resp.media_type,
        )  # fmt: skip
        self.conn.commit()
        if resp.status not in ok:
            raise SourceError(f"{url}: HTTP {resp.status}")
        body = resp.body
        if body[:2] == b"\x1f\x8b":
            body = gzip.decompress(body)
        return Fetched(body, raw.id, resp.status, resp.etag, resp.last_modified)


@dataclass
class Slice:
    digest: str
    state: dict[str, Any]  # kept in the cursor for the next run's request (validators)
    build: Callable[[], list[Report]]
    # Stored rows to leave as they are although `build` does not give them, by source key: those of
    # a report the source holds but that could not be read (decision 0885).
    keep: Callable[[str], bool] | None = None
    # For a slice read in parts, whether this read asked about a row, by source key: with the last
    # digest it confirms only those noted rows, also ones held back before. Without it an unchanged
    # slice confirms every noted row that was not held back.
    confirms: Callable[[str], bool] | None = None


class State(Protocol):
    """A state where several rows are one filing also has a method `filing(source_key) -> str`
    (see `filing` below). Two marks change what a scheduled run alerts on (`alerts`):
    `entry_filings`, where each bill entry of a row is a filing of its own, and `whole_slices`,
    where a slice is published once, whole."""

    abbr: str
    jurisdiction: str
    source: str  # ingest.runs.adapter and ingest.raw_objects.source

    def slices(self, floor: int, today: date) -> list[str]: ...

    def period(self, slice_id: str) -> tuple[date, date]:
        """The dates a slice's rows start in: how its stored rows are found."""
        ...

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        """None when the source says nothing changed, or has no file for the slice. Only the first
        is a read that can confirm a removal: see `Fetcher.unchanged`."""
        ...


def filing(source_key: str) -> str:
    """The filing a row is part of: the row itself, for a state that does not say. When a read adds
    or changes a row of a filing, the filing's rows it lacks are its old version, and go at once. So
    a state that names no filing never loses a row before the second read."""
    return source_key


def notes_of(entry: Mapping[str, Any], name: str) -> Notes:
    return {key: first for first, keys in entry.get(name, {}).items() for key in keys}


def with_notes(entry: Mapping[str, Any], missed: Notes, held: Notes) -> dict[str, Any]:
    """The cursor entry with these notes, always written the same way, and no key for none."""
    out = {k: v for k, v in entry.items() if k not in (MISSED, HELD)}
    for name, notes in ((MISSED, missed), (HELD, held)):
        for key in sorted(notes):
            out.setdefault(name, {}).setdefault(notes[key], []).append(key)
    return out


def is_due(first: str, now: datetime) -> bool:
    return now - datetime.fromisoformat(first) >= REMOVE_AFTER


def digest_of(*parts: bytes | str) -> str:
    out = hashlib.sha256()
    for part in parts:
        out.update(hashlib.sha256(part.encode() if isinstance(part, str) else part).digest())
    return out.hexdigest()


def floor_year(cur: Any, jurisdiction: str, today: date) -> int:
    """The first year of the oldest of the five newest regular sessions begun by today."""
    cur.execute(
        "select extract(year from start_date)::int from core.sessions"
        " where jurisdiction_id = %s and parent_id is null and kind <> 'special'"
        " and start_date <= %s order by start_date desc limit %s",
        (jurisdiction, today, SESSIONS_KEPT),
    )
    years = [int(r[0]) for r in cur.fetchall()]
    if not years:
        raise SourceError("no dated session in core.sessions: nothing to load")
    return min(years)


_COLUMNS = (
    "source_key text, org_id uuid, client_name_raw text, lobbyist_name text, period_start date,"
    " period_end date, compensation numeric, compensation_low numeric, compensation_high numeric,"
    " expenses numeric, filer_state_id text, client_state_id text, filer_key text,"
    " own_funds boolean, passed_through boolean, positions jsonb, bill_numbers integer[],"
    " bills_as_written text[], source_url text, raw_object_id bigint, hash text"
)
_NAMES = [c.split()[0] for c in _COLUMNS.split(",")][:-1]  # all but hash

_UPSERT = (
    f"insert into core.lobby_reports as r (jurisdiction_id, last_run_id, content_hash,"
    f" changed_at, {', '.join(_NAMES)})"
    f" select %s, %s, decode(x.hash, 'hex'), now(), {', '.join('x.' + n for n in _NAMES)}"
    f" from jsonb_to_recordset(%s::jsonb) as x({_COLUMNS})"
    " on conflict (source_key) do update set "
    + ", ".join(f"{n} = excluded.{n}" for n in _NAMES[1:])
    + ", last_run_id = excluded.last_run_id, content_hash = excluded.content_hash,"
    " changed_at = case when r.content_hash is distinct from excluded.content_hash"
    " or r.removed_at is not null then now() else r.changed_at end, removed_at = null"
)


def remove(conn: Any, run: Run, keys: list[str]) -> None:
    """Mark the rows removed, in the caller's transaction."""
    cur = conn.cursor()
    cur.execute(
        "update core.lobby_reports set removed_at = now(), changed_at = now(),"
        " last_run_id = %s where source_key = any(%s) and removed_at is null",
        (run.id, keys),
    )
    run.counts["reports_removed"] += cur.rowcount


def remove_due(conn: Any, run: Run, keys: list[str]) -> None:
    for at in range(0, len(keys), BATCH):
        remove(conn, run, keys[at : at + BATCH])
        conn.commit()


def batches(
    rows: list[dict[str, Any]], filing_of: Callable[[str], str]
) -> list[list[dict[str, Any]]]:
    """Rows in batches of about BATCH, each filing's together: an amendment that moves money between
    two rows, stopped between them, would count it twice. A filing over BATCH is one batch."""
    filings: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        filings.setdefault(filing_of(row["source_key"]), []).append(row)
    out: list[list[dict[str, Any]]] = []
    for of_one in filings.values():
        if not out or len(out[-1]) + len(of_one) > BATCH:
            out.append([])
        out[-1] += of_one
    return out


def _payload(rows: list[dict[str, Any]]) -> str:
    return json.dumps(rows, default=str)


def write_slice(
    conn: Any, run: Run, state: State, slice_id: str, reports: list[Report],
    orgs: Mapping[str, str], floor: int, begin: Callable[[Notes, bool], None], *, now: datetime,
    notes: Notes, allow_loss: bool = False, keep: Callable[[str], bool] | None = None,
    gate: alerts.Gate | None = None,
) -> tuple[Notes, Notes]:  # fmt: skip
    """Make the slice's stored rows equal `reports`, writing only those that differ, and return the
    notes for the rows still to be removed and for those `keep` held back. `begin` runs before the
    first batch, with the earlier notes that still hold, and not at all when no row differs and no
    noted row is back. Rows from before the floor year are not loaded any more and stay as they
    are."""
    start, end = state.period(slice_id)
    start = max(start, date(floor, 1, 1))
    cur = conn.cursor()
    cur.execute(
        "select source_key, encode(content_hash, 'hex'), org_id::text, removed_at is not null,"
        " period_start, filer_state_id from core.lobby_reports"
        " where jurisdiction_id = %s and filer_key is not null"
        " and period_start between %s and %s",
        (state.jurisdiction, start, end),
    )
    stored = {str(r[0]): (r[1], r[2], bool(r[3]), r[4], r[5]) for r in cur.fetchall()}
    conn.commit()
    live = [k for k, v in stored.items() if not v[2]]
    keys = {rep.source_key for rep in reports}
    gone = [k for k in live if k not in keys]
    held: Notes = {}
    if keep is not None:
        kept = {k for k in gone if keep(k)}
        gone = [k for k in gone if k not in kept]
        held = {k: notes[k] for k in kept if k in notes}
        run.counts["reports_kept"] += len(kept)
    if not reports and live and len(gone) == len(live):  # a read of a part may find nothing in it
        raise SourceError(f"{slice_id}: the source returned no rows; the stored rows stay")
    if len(gone) * 3 > len(live) and not allow_loss:
        raise SourceError(
            f"{slice_id}: {len(gone)} of {len(live)} stored rows are not in the source, more than"
            " a third; nothing was changed (--allow-loss applies it)"
        )
    filing_of: Callable[[str], str] = getattr(state, "filing", filing)
    changed: list[dict[str, Any]] = []
    rewritten: set[str] = set()  # the filings with a row this read added or changed
    altered: set[str] = set()  # those with a stored row it changed
    added: list[alerts.New] = []
    edited: list[alerts.New] = []  # stored rows whose words changed
    for rep in reports:
        row = rep.row(state.abbr)
        row["org_id"] = None if rep.own_funds else orgs.get(rep.client_name_raw)
        old = stored.get(rep.source_key)
        if old is None:
            run.counts["reports_added"] += 1
            added.append((rep, row))
        elif old[0] != row["hash"] or old[2]:
            run.counts["reports_changed"] += 1
            altered.add(filing_of(rep.source_key))
            if not old[2]:  # a row that is back is not news
                edited.append((rep, row))
        elif old[1] != row["org_id"]:
            run.counts["reports_relinked"] += 1  # our match moved, not the report
            changed.append(row)
            continue
        else:
            run.counts["reports_unchanged"] += 1
            continue
        rewritten.add(filing_of(rep.source_key))
        changed.append(row)
    replaced: dict[str, list[str]] = {}
    due: list[str] = []
    missed: Notes = {}
    for key in gone:
        if (of := filing_of(key)) in rewritten:
            replaced.setdefault(of, []).append(key)
        elif allow_loss or key in notes and is_due(notes[key], now):
            due.append(key)
        else:
            missed[key] = notes.get(key) or now.isoformat()
    run.counts["reports_missed"] += sum(1 for key in missed if key not in notes)
    back = notes.keys() & keys
    run.counts["reports_back"] += len(back)
    if changed or due or back:
        # Never this run's own notes: only a finished run's may remove a row. Those of rows that are
        # back go now, or a stopped run would leave them to remove the row at its next miss.
        begin({k: first for k, first in notes.items() if k not in back}, bool(changed or due))
    if gate is not None:
        entries: list[alerts.New] = []
        if gate.entry_filings and gate.may(slice_id):
            entries = alerts.new_entries(cur, edited)
        news = gate.news(
            slice_id, added, entries=entries, live=len(live), counts=run.counts,
            replaced=alerts.replaces(filing_of, gone, stored, altered),
        )  # fmt: skip
        if news:
            # One transaction: the rows, their bill links and events, or none of them.
            done = {r["source_key"] for _, r in news}
            whole = [r for r in changed if r["source_key"] in done]  # news may be part of a row
            cur.execute(_UPSERT, (state.jurisdiction, run.id, _payload(whole)))
            alerts.record(cur, run, state, filing_of, news)
            conn.commit()
            changed = [r for r in changed if r["source_key"] not in done]
    for batch in batches(changed, filing_of):
        cur.execute(_UPSERT, (state.jurisdiction, run.id, _payload(batch)))
        # In one commit with its filing's new version. A run stopped between the two would leave
        # both, and the next would find the new version unchanged.
        old_version = [
            key for of in dict.fromkeys(filing_of(row["source_key"]) for row in batch)
            for key in replaced.pop(of, ())
        ]  # fmt: skip
        if old_version:
            remove(conn, run, old_version)
        conn.commit()
    remove_due(conn, run, due)
    return missed, held


# Each current row's bills by rule 6's key: the session, type and base number the state's own
# number states. The links wanted go to an indexed, analyzed temp table first (as CTEs the
# removal compared them row by row: minutes for Colorado), then only differences are written.
# Other jurisdictions' links are not touched.
_LINK_STEPS = (
    "set local work_mem = '64MB'",
    """
    create temp table s_refs on commit drop as
    select r.org_id, r.period_start, r.source_key, b.id as bill_id
    from core.lobby_reports r
    cross join lateral (
      select distinct p->>'session' as session, p->>'type' as bill_type,
             (p->>'number')::int as number
      from jsonb_array_elements(r.positions) p) p
    left join core.sessions s on s.jurisdiction_id = :J and s.identifier = p.session
    left join core.bills b on b.session_id = s.id and b.bill_type = p.bill_type
      and b.base_number = p.number
    where r.jurisdiction_id = :J and r.filer_key is not null and r.removed_at is null
    """,
    """
    create temp table s_links on commit drop as
    select org_id, bill_id, period_start,
           jsonb_build_object('reports', jsonb_agg(
             jsonb_build_object('source_key', source_key) order by source_key)) as evidence
    from s_refs where bill_id is not null and org_id is not null
    group by 1, 2, 3
    """,
    "create unique index on s_links (org_id, bill_id, period_start)",
    "analyze s_links",
)
_LINK_WRITE = """
insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
select org_id, bill_id, period_start, 'report', evidence from s_links
on conflict (org_id, bill_id, period_start, via) do update set evidence = excluded.evidence
  where core.lobby_bill_links.evidence is distinct from excluded.evidence
"""
_LINK_DROP = """
delete from core.lobby_bill_links l using core.bills b
where l.via = 'report' and b.id = l.bill_id and b.jurisdiction_id = :J and not exists (
  select 1 from s_links f
  where f.org_id = l.org_id and f.bill_id = l.bill_id and f.period_start = l.period_start)
"""


def link_bills(cur: Any, jurisdiction: str) -> dict[str, int]:
    """Make the jurisdiction's report links match its rows. Runs in the caller's transaction."""
    literal = "'" + jurisdiction.replace("'", "''") + "'"
    for sql in _LINK_STEPS:
        cur.execute(sql.replace(":J", literal))
    cur.execute("select count(*), count(bill_id), (select count(*) from s_links) from s_refs")
    refs, matched, links = cur.fetchone()
    cur.execute(_LINK_WRITE)
    written = cur.rowcount
    cur.execute(_LINK_DROP.replace(":J", literal))
    dropped = cur.rowcount
    cur.execute("drop table s_refs, s_links")
    return {"bill_refs": int(refs), "bill_refs_matched": int(matched), "bill_links": int(links),
            "bill_links_written": int(written), "bill_links_dropped": int(dropped)}  # fmt: skip


def run_state(
    conn: Any, client: Client, store: RawStore, state: State, today: date | None = None,
    *, allow_loss: bool = False, now: datetime | Callable[[], datetime] | None = None,
    scheduled: bool = False,
) -> Run:  # fmt: skip
    """`now` is the clock, asked once after each slice's read, or one time for all of them.
    `scheduled` says that this is the schedule's run, the only kind that records events."""
    today = today or date.today()

    def clock() -> datetime:
        return now() if callable(now) else now or datetime.now(UTC)

    before = load_cursor(conn, state.source, state.jurisdiction).value
    slices: dict[str, Any] = dict(before.get("slices", {}))
    # A stamp too: a stopped run clears a slice's digest, and with one slice that is every digest,
    # though the state is loaded and its alerts are still owed (decision 0956).
    loaded = any("digest" in s or alerts.ALERTS in s for s in slices.values())
    run = Run(conn, state.source, "live" if loaded else "backfill", state.jurisdiction)
    conn.commit()
    status = None
    cursor = dict(before)
    finished: dict[str, Any] = {}  # saved with the bill links
    gate = alerts.Gate(state, dict(slices), scheduled, run.kind, today)

    def unsized(slice_id: str) -> int | None:
        """The stored rows of a slice this run does not parse, counted once for the alert
        limit (`alerts.SIZE`): a new slice is measured against those already stored."""
        entry = slices.get(slice_id, {})
        if not scheduled or alerts.SIZE in entry or "digest" not in entry:
            return None
        start, end = state.period(slice_id)
        cur = conn.cursor()
        cur.execute(
            "select count(*) from core.lobby_reports where jurisdiction_id = %s"
            " and filer_key is not null and removed_at is null and period_start between %s and %s",
            (state.jurisdiction, max(start, date(floor, 1, 1)), end),
        )
        rows = int(cur.fetchone()[0])
        conn.commit()
        return rows

    def begin(slice_id: str, kept: dict[str, Any], notes: Notes, writes: bool = True) -> None:
        """Commit that this slice's rows, and the links, no longer match any saved digest, and
        with `writes` that the place's rollup is owed."""
        entry = gate.stopped(
            slice_id, {k: v for k, v in kept.items() if k not in (*VALIDATORS, "digest")}
        )
        slices[slice_id] = with_notes(entry, notes, {})
        cursor.update(slices=dict(slices), relink=True)
        if writes:
            cursor[ROLLUP_OWED] = True
        save_cursor(conn, state.source, state.jurisdiction, Cursor(dict(cursor)))

    try:
        cur = conn.cursor()
        floor = floor_year(cur, state.jurisdiction, today)
        matcher = OrgMatcher(cur, source=state.source)
        fetch = Fetcher(conn, run, client, store, state.source)
        wanted = state.slices(floor, today)
        for slice_id in wanted:
            last = slices.get(slice_id, {})
            missed, held = notes_of(last, MISSED), notes_of(last, HELD)
            try:
                fetch.unchanged = False
                got = state.read(slice_id, floor, fetch, last)
                read_at = clock()
                if got is None or got.digest == last.get("digest"):
                    run.counts["slices_unchanged"] += 1
                    entry = last if got is None else {"digest": got.digest, **got.state}
                    # The same source lacks the same rows: a second read, with nothing to parse.
                    same = got is not None or fetch.unchanged and "digest" in last
                    notes = {**missed, **held}
                    asked = got.confirms if got and got.confirms else missed.__contains__
                    due = [
                        k for k, t in notes.items()
                        if same and asked(k) and (allow_loss or is_due(t, read_at))
                    ]  # fmt: skip
                    if due:
                        begin(slice_id, entry, notes)
                        remove_due(conn, run, due)
                        for key in due:
                            missed.pop(key, None)
                            held.pop(key, None)
                    elif got is None:
                        if "digest" in last:  # stamped, though nothing was read
                            finished[slice_id] = gate.entry(
                                slice_id, last, read=False, rows=unsized(slice_id)
                            )
                        continue
                else:
                    reports = got.build()
                    orgs = matcher.resolve_names(
                        [r.client_name_raw for r in reports if not r.own_funds]
                    )
                    entry = {"digest": got.digest, **got.state}
                    missed, held = write_slice(
                        conn, run, state, slice_id, reports, orgs, floor,
                        partial(begin, slice_id, got.state), now=read_at, notes={**missed, **held},
                        allow_loss=allow_loss, keep=got.keep, gate=gate,
                    )  # fmt: skip
                    rows = len(reports)
                    entry = gate.entry(slice_id, entry, read=True, rows=rows)
                    finished[slice_id] = with_notes(entry, missed, held)
                    continue
                entry = gate.entry(slice_id, entry, read=got is not None, rows=unsized(slice_id))
                finished[slice_id] = with_notes(entry, missed, held)
            except Exception as err:  # noqa: BLE001 - logged; the other slices still load
                conn.rollback()
                matcher.cache.clear()
                run.error(slice_id, f"{type(err).__name__}: {err}")
        if wanted and len(run.errors) == len(wanted):
            status = "failed"  # nothing was checked, so the pages' as-of time must not move
        run.counts.update(matcher.counts)
        # Bills can arrive after the reports that name them, so relink when either has moved.
        cur.execute(
            "select count(*) from core.bills where jurisdiction_id = %s", (state.jurisdiction,)
        )
        bills = int(cur.fetchone()[0])
        if cursor.pop("relink", False) or bills != before.get("bills"):
            linked = link_bills(cur, state.jurisdiction)
            run.counts.update(linked)
            if linked["bill_links_written"] or linked["bill_links_dropped"]:
                cursor[ROLLUP_OWED] = True  # in one commit with the links
        cursor.update(slices={**slices, **finished}, bills=bills)
        if cursor != before:  # one commit with the links
            save_cursor(conn, state.source, state.jurisdiction, Cursor(cursor))
        conn.commit()
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        if not isinstance(err, Exception):
            raise
    finally:
        run.finish(status)
        conn.commit()
    return run


def refresh_rollups(conn: Any, state: State, *, checked: bool = True) -> None:
    """After a load. A run that wrote rows or links rolls its place up at once, so an alert's page
    has the filing; one that wrote nothing waits for MIN_HOURS. The note a write leaves in the
    loader's cursor (`ROLLUP_OWED`) goes only when a rollup of the place has finished, so a failed
    or stopped one is made again by the next run (decision 0956). A run that read nothing
    (`checked` false) has nothing to roll up unless it owes one."""
    owed = load_cursor(conn, state.source, state.jurisdiction).value.get(ROLLUP_OWED)
    conn.commit()
    if not (owed or checked):
        return
    finished: list[str] = []
    rollups.refresh_quietly(
        source=(state.jurisdiction, state.source), min_hours=0 if owed else None, finished=finished
    )
    if owed and state.jurisdiction in finished:
        cursor = load_cursor(conn, state.source, state.jurisdiction).value
        cursor.pop(ROLLUP_OWED, None)
        save_cursor(conn, state.source, state.jurisdiction, Cursor(cursor))
        conn.commit()
