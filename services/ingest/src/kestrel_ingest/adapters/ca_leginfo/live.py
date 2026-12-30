"""California's daily runner (K-109, decision 0160).

    python -m kestrel_ingest.adapters.ca_leginfo.live

Every cron start in session, once a day out of session (decision 0149, section 1):

1. **First run** (no cursor): a backfill. It reads the newest full dump,
   `pubinfo_daily_<Day>.zip` (about 1.1 GB, all of the current session), stores every bill's
   rows in `ingest.ca_pubinfo_bills`, and commits each bill as a backfill: no events, no
   deliveries (rule 5). The bills still to commit are kept in the cursor, so a stopped run
   resumes there without reading the dump again.
2. **Every run after**: a conditional GET of each nightly incremental, `pubinfo_Mon.zip` to
   `pubinfo_Sat.zip`. The Legislature rewrites a day's file only on a day with changes, so
   most answer 304. A file newer than the last one applied is applied to the stored rows,
   oldest first, and each bill it names is committed as a live run.
3. **Once a week**: the newest full dump again. Every bill is rebuilt from it, as the
   Legislature's own Sunday reload does, and each bill whose snapshot then differs from the
   stored rows' is a change the incrementals missed: it is counted (`full_check_differences`)
   and committed.

Every zip goes to raw storage with its `ingest.raw_objects` row before it is read (rule 3).
Each version's text is read from the zip's `.lob` XML while the zip is in memory, and written to
the version after its bill is committed (`text.py`, K-184). No `fetch_text` job is queued for a
California version: its leginfo link sits behind the challenge.
Only `downloads.leginfo.legislature.ca.gov` is fetched, never `leginfo.legislature.ca.gov`
(a Cloudflare challenge). The downloads host has no robots.txt (HTTP 404), so every path is
allowed; `PoliteClient` sends the rule 13 User-Agent at 1 request per second.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

from kestrel_ingest.adapters.ca_leginfo import mirror
from kestrel_ingest.adapters.ca_leginfo import text as ca_text
from kestrel_ingest.adapters.ca_leginfo.parse import SOURCE, TZ, NotABill, parse_bill
from kestrel_ingest.adapters.ca_leginfo.pubinfo import read_zip
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.identity import CA
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor
from kestrel_ingest.snapshot import BillSnapshot

HOST = "https://downloads.leginfo.legislature.ca.gov"
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat")  # the incrementals; there is no Sunday file
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
FULL_EVERY = timedelta(days=7) - fast.SLACK
# The full dump of a day is written by about 9:25 PM Pacific. Reading the dump of the Pacific
# day 22 hours ago never reads one that is still being written.
DUMP_LAG = timedelta(hours=22)
BATCH = 250  # bills committed between cursor saves


def incremental_url(day: str) -> str:
    return f"{HOST}/pubinfo_{day}.zip"


def full_url(now: datetime) -> str:
    day = fast.local_today(now - DUMP_LAG, TZ)
    return f"{HOST}/pubinfo_daily_{WEEKDAYS[day.weekday()]}.zip"


def _stamp(last_modified: str | None) -> str | None:
    """An HTTP date as an ISO time in UTC, which sorts and compares as text."""
    if not last_modified:
        return None
    return parsedate_to_datetime(last_modified).astimezone(UTC).isoformat()


# --- sessions ----------------------------------------------------------------------------------


def _first_monday_of_december(year: int) -> date:
    d = date(year, 12, 1)
    return d + timedelta(days=(7 - d.weekday()) % 7)


def ensure_sessions(conn: Any, snaps: Iterable[BillSnapshot]) -> set[str]:
    """The California sessions the bills name, when Open States has not made them yet. A
    regular session convenes the first Monday of December of an even year and adjourns on
    November 30 two years later (California Constitution, article IV, section 3). A special
    session's dates are not in pubinfo. Returns the sessions this call created: the bills that
    bring a new session in are its first read, written as a backfill (K-250, rule 5)."""
    cur = conn.cursor()
    made: set[str] = set()
    for identifier in sorted({s.session_identifier for s in snaps}):
        first = int(identifier[:4])
        if " " in identifier:
            name = f"{first}-{first + 1} {identifier.split(' ', 1)[1]}"
            kind, start, end = "special", None, None
        else:
            name = f"{first}-{first + 1} Regular Session"
            kind = "biennium"
            start, end = _first_monday_of_december(first - 1), date(first + 1, 11, 30)
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
            " on conflict (jurisdiction_id, identifier) do nothing returning id",
            (CA, identifier, name, kind, start, end),
        )
        if cur.fetchone() is not None:
            made.add(identifier)
    conn.commit()
    return made


# --- the cursor --------------------------------------------------------------------------------
#
# {"validators": {url: {"etag", "last_modified"}},  conditional GETs (fast.fetch_if_changed)
#  "loaded_through": ISO time,   Last-Modified of the newest zip applied to the stored rows
#  "full_checked_at": ISO time,  the last full dump read
#  "pending": {bill_id: raw_object_id},  stored rows not yet committed
#  "backfill": true,             while the first load's bills are pending
#  "quiet_retry": [bill_id],     pending bills of a session a run created, still written quietly
#  "checked_at": ISO time}       the last run (the once-a-day rule out of session)


def _save_cursor(conn: Any, state: dict[str, Any]) -> None:
    """Upsert the cursor inside the caller's transaction, so stored rows and the cursor that
    names their pending bills commit together."""
    conn.cursor().execute(
        "insert into ingest.cursors (adapter, jurisdiction_id, cursor) values (%s, %s, %s::jsonb)"
        " on conflict (adapter, jurisdiction_id)"
        " do update set cursor = excluded.cursor, updated_at = now()",
        (SOURCE, CA, json.dumps(state, sort_keys=True)),
    )


def _store(ctx: RunContext, key: str, part: RawPart) -> int:
    return ctx.sink(RawObject(RawRef(SOURCE, key), (part,)))[part.name]


# --- the steps ---------------------------------------------------------------------------------


def _snapshot(bill_id: str, doc: mirror.Doc, codes: mirror.Codes) -> BillSnapshot | None:
    try:
        return parse_bill(bill_id, doc, codes)
    except NotABill:
        return None


def _fetch_full(ctx: RunContext, state: dict[str, Any]) -> tuple[RawPart, str] | None:
    """The newest full dump, or None when it is the one already read (304)."""
    url = full_url(ctx.now)
    part = fast.fetch_if_changed(ctx.client, "full", url, state["validators"])
    if part is None:
        return None
    stamp = _stamp(state["validators"].get(url, {}).get("last_modified"))
    if stamp is None:
        raise FetchFailed(f"{url}: no Last-Modified, so the incrementals cannot be ordered")
    return part, stamp


def _first_load(ctx: RunContext, state: dict[str, Any]) -> None:
    fetched = _fetch_full(ctx, state)
    if fetched is None:  # validators without a load: a cursor written by hand
        raise FetchFailed("the full dump answered 304 before any load")
    part, stamp = fetched
    del fetched
    raw_id = _store(ctx, f"full/{stamp}", part)
    tables = read_zip(part.body)
    prior = ca_text.stored_fields(ctx.conn)
    texts = _read_texts(ctx, part, tables, prior)
    del part
    docs = mirror.build(tables)
    ca_text.apply_texts(docs, texts, prior)
    codes = mirror.used_codes(docs.values(), mirror.codes_of(tables))
    del tables
    mirror.save_codes(ctx.conn, codes)
    mirror.save_docs(ctx.conn, docs)
    state.update(
        loaded_through=stamp,
        full_checked_at=ctx.now.isoformat(),
        pending=dict.fromkeys(sorted(docs), raw_id),
        backfill=True,
    )
    ctx.counts["bills_loaded"] += len(docs)
    _save_cursor(ctx.conn, state)
    ctx.conn.commit()


def _apply_incrementals(ctx: RunContext, state: dict[str, Any]) -> None:
    fresh: list[tuple[str, str, RawPart]] = []
    for day in DAYS:
        url = incremental_url(day)
        part = fast.fetch_if_changed(ctx.client, f"pubinfo_{day}", url, state["validators"])
        if part is None:
            ctx.counts["not_modified"] += 1
            continue
        stamp = _stamp(state["validators"].get(url, {}).get("last_modified"))
        if stamp is None:
            raise FetchFailed(f"{url}: no Last-Modified, so the incrementals cannot be ordered")
        fresh.append((stamp, day, part))
    for stamp, day, part in sorted(fresh, key=lambda f: (f[0], f[1])):
        raw_id = _store(ctx, f"{day}/{stamp}", part)
        if stamp <= state["loaded_through"]:
            ctx.counts["zips_older"] += 1  # already in the rows (the first load's own night)
            continue
        tables = read_zip(part.body)
        docs = mirror.load_docs(ctx.conn, _bills_named(tables))
        prior = ca_text.text_fields(ca_text.doc_versions(docs))
        texts = _read_texts(ctx, part, tables, prior)
        touched = mirror.apply(docs, tables)
        ca_text.apply_texts(docs, texts, prior)
        codes = mirror.codes_of(tables)
        touched |= mirror.bills_with_hearings(ctx.conn, codes["agenda"])
        mirror.save_codes(ctx.conn, codes)
        mirror.save_docs(ctx.conn, {b: docs[b] for b in touched if b in docs})
        state["pending"].update(dict.fromkeys(sorted(touched), raw_id))
        state["loaded_through"] = stamp
        _save_cursor(ctx.conn, state)
        ctx.conn.commit()
        ctx.counts["zips_applied"] += 1
        ctx.counts["bills_touched"] += len(touched)


def _read_texts(
    ctx: RunContext, part: RawPart, tables: dict[str, list[Any]], prior: dict[str, Any]
) -> dict[str, Any]:
    """The text of each version row in a stored zip (K-184)."""
    return ca_text.read_texts(
        ctx.store,
        part.body,
        tables.get("BILL_VERSION_TBL", ()),
        prior,
        object_key(SOURCE, part.sha256),
        ctx.counts,
    )


def _bills_named(tables: dict[str, list[Any]]) -> set[str]:
    out = {str(r["bill_id"]) for rows in tables.values() for r in rows if r.get("bill_id")}
    for r in tables.get("BILL_VERSION_AUTHORS_TBL", ()):
        bill = mirror.bill_of_version(str(r["bill_version_id"]))
        if bill:
            out.add(bill)
    return out


def _full_check(ctx: RunContext, state: dict[str, Any]) -> None:
    """Rebuild every bill from the newest full dump and count the bills the incrementals got
    wrong. A dump older than the newest incremental already applied is not read over it."""
    fetched = _fetch_full(ctx, state)
    if fetched is None:
        ctx.counts["full_not_modified"] += 1
        return
    part, stamp = fetched
    del fetched
    raw_id = _store(ctx, f"full/{stamp}", part)
    if stamp < state["loaded_through"]:
        ctx.counts["full_older"] += 1  # read again once a newer dump is posted
        return
    tables = read_zip(part.body)
    prior = ca_text.stored_fields(ctx.conn)
    texts = _read_texts(ctx, part, tables, prior)
    del part  # the dump is stored; free its bytes before the documents are built
    new_docs = mirror.build(tables)
    # A version whose text changed is written again, though its bill's snapshot did not change.
    retext = ca_text.apply_texts(new_docs, texts, prior)
    old_codes = mirror.load_codes(ctx.conn)
    new_codes = mirror.load_codes(ctx.conn)
    mirror.merge_codes(new_codes, mirror.codes_of(tables))
    del tables
    new_codes = mirror.used_codes(new_docs.values(), new_codes)
    years = sorted({b[:8] for b in new_docs})
    old_docs = mirror.load_docs(ctx.conn, session_years=years)
    ctx.conn.commit()
    missed: list[str] = []
    for bill_id, doc in sorted(new_docs.items()):
        new = _snapshot(bill_id, doc, new_codes)
        old_doc = old_docs.get(bill_id)
        old = None if old_doc is None else _snapshot(bill_id, old_doc, old_codes)
        if new is None and old is None:
            continue
        if (
            new is None
            or old is None
            or content_hash(normalize(new)) != content_hash(normalize(old))
        ):
            missed.append(bill_id)
    ctx.counts["full_check_differences"] += len(missed)
    ctx.counts["full_check_absent"] += sum(
        1 for b, d in old_docs.items() if b not in new_docs and d
    )
    mirror.save_codes(ctx.conn, new_codes)
    mirror.save_docs(ctx.conn, new_docs)
    state["pending"].update(dict.fromkeys(sorted(set(missed) | retext), raw_id))
    state["loaded_through"] = stamp
    state["full_checked_at"] = ctx.now.isoformat()
    _save_cursor(ctx.conn, state)
    ctx.conn.commit()


def _retry_texts(ctx: RunContext, state: dict[str, Any]) -> None:
    """Publish again the text of bills whose text failed in an earlier run (K-184). The mirror
    already holds those texts' hashes, so neither the incrementals nor the weekly check would
    notice them again. A bill whose text fails again stays on the list."""
    retry = sorted(state.pop("text_retry", []))
    still: set[str] = set()
    for start in range(0, len(retry), BATCH):
        docs = mirror.load_docs(ctx.conn, retry[start : start + BATCH])
        ctx.conn.commit()
        errors, failed = ca_text.publish(ctx.conn, ctx.store, docs, ctx.counts)
        ctx.errors += errors
        still |= failed
    if still:
        state["text_retry"] = sorted(still)


def _commit_pending(ctx: RunContext, state: dict[str, Any]) -> None:
    _retry_texts(ctx, state)
    pending: dict[str, int] = state["pending"]
    order = sorted(pending)
    codes = mirror.load_codes(ctx.conn)
    ensure_state(ctx.conn, "ca")
    ctx.conn.commit()
    fresh: set[str] = set()  # sessions this run created: their bills are written quietly
    # A bill of a new session that failed is still its session's first read when retried.
    quiet_retry: set[str] = set(state.get("quiet_retry", []))
    for start in range(0, len(order), BATCH):
        batch = order[start : start + BATCH]
        docs = mirror.load_docs(ctx.conn, batch)
        ctx.conn.commit()
        snaps: dict[str, BillSnapshot] = {}
        for bill_id in batch:
            snap = _snapshot(bill_id, docs.get(bill_id) or mirror.empty_doc(), codes)
            if snap is None:
                ctx.counts["skipped"] += 1
                pending.pop(bill_id)
            else:
                snaps[bill_id] = snap
        fresh |= ensure_sessions(ctx.conn, snaps.values())
        committed: list[str] = []
        for bill_id, snap in snaps.items():
            quiet = snap.session_identifier in fresh or bill_id in quiet_retry
            try:
                done = commit_snapshot(
                    ctx.conn,
                    snap,
                    run_id=ctx.run_id,
                    run_kind="backfill" if quiet else ctx.kind,
                    raw_object_id=pending[bill_id],
                    timezone=TZ,
                )
            except Exception as e:  # one bad bill must not stop the run; it stays pending
                ctx.conn.rollback()
                ctx.errors.append({"ref": bill_id, "error": f"{type(e).__name__}: {e}"})
                if quiet:
                    quiet_retry.add(bill_id)
                continue
            quiet_retry.discard(bill_id)
            ctx.counts["changed" if done.changed else "unchanged"] += 1
            ctx.counts["events"] += done.recorded
            pending.pop(bill_id)
            committed.append(bill_id)
        # Each committed bill's versions get the text read from the zips (K-184). A bill whose
        # text failed goes on the retry list, which the next run publishes first; the bill
        # itself is committed, so it leaves the pending list and never holds a backfill open.
        errors, failed = ca_text.publish(
            ctx.conn, ctx.store, {b: docs[b] for b in committed if b in docs}, ctx.counts
        )
        ctx.errors += errors
        if failed:
            state["text_retry"] = sorted(set(state.get("text_retry", [])) | failed)
        state["quiet_retry"] = sorted(quiet_retry & set(pending))
        _save_cursor(ctx.conn, state)
        ctx.conn.commit()


def run_live(
    conn: Any, client: Any, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, CA).value
    session = fast.in_session(conn, CA, today) or fast.prefiling(conn, CA, today)
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=bool(cursor.get("backfill")),
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("ca-leginfo"),
    )
    if not due:
        return None
    kind: RunKind = "backfill" if not cursor or cursor.get("backfill") else "live"
    state: dict[str, Any] = {"validators": {}, "pending": {}, **cursor}

    def work(ctx: RunContext) -> None:
        if "loaded_through" not in state:
            _first_load(ctx, state)
        elif kind == "live":
            _apply_incrementals(ctx, state)
            last = state.get("full_checked_at")
            if last is None or now - datetime.fromisoformat(last) >= FULL_EVERY:
                _full_check(ctx, state)
        _commit_pending(ctx, state)
        if not state["pending"]:
            state.pop("backfill", None)
        state["checked_at"] = now.isoformat()
        _save_cursor(ctx.conn, state)
        ctx.conn.commit()
        ctx.counts["pending"] = len(state["pending"])

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=CA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


# K-762 (decision 0726): no poll probe. The nightly pubinfo zip is cheap to check, but the data
# is written nightly (about 05:20 UTC), so a 15-second probe adds nothing between builds. It
# keeps its hourly cron line.
def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ca_leginfo.live",
        run=lambda conn, client, store: run_live(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
