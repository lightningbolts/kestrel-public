"""Open States live runs: the `os` rows a scraper run changed, to core, with events (K-06).

    python -m kestrel_ingest.openstates.live due --state or
    python -m kestrel_ingest.openstates.live run --state or --scrape-dir DIR

The scraper image in infra/openstates/ (GPL-3.0, its own container) scrapes one state and
imports it into `os` as kestrel_scraper. Then `run`, on the worker server:

1. Stores the scrape's JSON output (DIR, the image's data directory for the state) in object
   storage as one gzipped tar, with one ingest.raw_objects row, before reading any row
   (rule 3). Every core row the run writes points at it.
2. Reads the bills and votes whose `updated_at` is past the state's cursor in ingest.cursors
   (openstates-core moves a bill's `updated_at` when its actions or other children change).
3. Builds each changed bill's `BillSnapshot` with the same SQL reader as the backfill
   (`openstates.source`) and sends it to the shared committer as a 'live' run, so it records
   events (rule 26). Where a fast adapter is primary (Washington), the committer's source
   precedence keeps the fast adapter's fields (decision 0014).
4. Moves the cursor only when every changed bill committed, so a bill that failed to commit
   is read again next time. Rows the reader cannot parse are logged in the run's errors.

The first run of a state whose history came from the K-03 dump is a baseline (`is_baseline`,
decision 0043): it writes like a backfill, with no events, because the dump and the live
database give the same bills and roll calls different Open States ids.

Bill versions (decision 0057) reached core only after the first live runs. Until a state's
cursor says `versions_seeded`, a run records no `version.added` event for the versions a
changed bill gains, then gives every other stored bill its versions in a second run of its
own, logged as a backfill (`seed_live_versions`), and queues a text job for every version of
the state that has no text. From then on a new version is news.

`due` exits 0 when a run is due and 3 when not: every 6 hours while the state is in session,
daily out of session (spec section 2). infra/openstates/scheduled-run.sh calls it from cron.

A past session (decision 0380), scraped on its own by hand after a scraper fix:

    python -m kestrel_ingest.openstates.live check-session --state mi --session 2023-2024
    python -m kestrel_ingest.openstates.live run --state mi --scrape-dir DIR \
        --session 2023-2024 --backfill

`check-session` exits 0 for a session that ended before today and 2 otherwise. `run --session
--backfill` writes every bill of that session as a backfill run, with no events (rule 5), and
records in the cursor the newest `updated_at` it wrote, so the next live run skips those rows
(`past_session_state`). It exits 0, 4 when some bills failed (the watermark is saved, so it can
be repeated), or 2 for a session that has not ended.

Nothing here imports Open States code (AGENTS.md rule 22): the os tables are read with SQL and
the scrape output is stored as bytes, never parsed.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import sys
import tarfile
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.db import connect
from kestrel_ingest.merge_carryover import carryover_merged
from kestrel_ingest.openstates.backfill import ensure_jurisdiction, ensure_session
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS, Jurisdiction
from kestrel_ingest.openstates.numbering import TERMS
from kestrel_ingest.openstates.source import (
    ACTION_COMMITTEE,
    POSITIONS,
    SOURCE,
    Group,
    _Chambers,
    action_committee,
    parse_os_date,
    read_groups,
    read_orgs,
    read_session,
    session_dates,
)
from kestrel_ingest.pipeline import commit as committer
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot, relink_casts, write_loose_votes
from kestrel_ingest.pipeline.normalize import action_hash
from kestrel_ingest.pipeline.normalize import clean as normalize_text
from kestrel_ingest.pipeline.precedence import primary_source
from kestrel_ingest.pipeline.raw_store import LocalRawStore, R2RawStore, RawStore
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import CastSnap, CommitteeSnap
from kestrel_ingest.text.backfill import due_versions
from kestrel_ingest.text.backfill import queue as queue_text

IN_SESSION_EVERY = timedelta(hours=6)
OUT_OF_SESSION_EVERY = timedelta(hours=24)
# Cron fires on the hour; a run that finished a little late still counts for the next slot.
SLACK = timedelta(minutes=30)
NOT_DUE = 3
PARTIAL = 4  # a past-session backfill that wrote its watermark but not every bill
MAX_LOGGED_ERRORS = 200
EPOCH = "1970-01-01T00:00:00+00:00"
# States Open States never runs live for, with the reason (decision 0014). Their bills still
# come from the Open States backfill of bulk files (K-03).
NOT_RUN = {
    "wa": "robots.txt on app.leg.wa.gov disallows the scraper; the fast adapter (wa-wslws) is"
    " the only live Washington source",
}


def pack_scrape(scrape_dir: Path) -> tuple[bytes, datetime]:
    """The scrape's JSON files as one gzipped tar, byte-identical for identical files (sorted
    names, zeroed times and owners), and the newest file's time as the fetch time."""
    files = sorted(p for p in scrape_dir.glob("*.json") if p.is_file())
    if not files:
        raise FileNotFoundError(f"no scrape output (*.json) in {scrape_dir}")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for path in files:
                data = path.read_bytes()
                info = tarfile.TarInfo(path.name)
                info.size = len(data)
                info.mtime = 0
                info.mode = 0o644
                tar.addfile(info, io.BytesIO(data))
    newest = max(p.stat().st_mtime for p in files)
    return buf.getvalue(), datetime.fromtimestamp(newest, UTC)


def store_scrape(conn: Any, store: RawStore, run_id: int, j: Jurisdiction, scrape_dir: Path) -> int:
    body, fetched_at = pack_scrape(scrape_dir)
    raw = RawObject(
        RawRef(SOURCE, j.abbr),
        (
            RawPart(
                name="scrape",
                url=f"openstates-scrape://{j.abbr}/bills",
                fetched_at=fetched_at,
                http_status=200,
                media_type="application/gzip",
                body=body,
            ),
        ),
    )
    return store_raw(conn, store, run_id, raw)["scrape"]


def changed_since(conn: Any, j: Jurisdiction, cursor: Cursor) -> tuple[set[str], set[str], Cursor]:
    """(changed bill ids, Open States session ids they are in, the next cursor).

    A row of an Open States session that a past-session backfill wrote (`past_session_state`)
    and that has not changed since is skipped: the backfill wrote it as history, and a live run
    would announce it (decision 0380). The cursor still moves past it."""
    since = str(cursor.value.get("updated_at") or EPOCH)
    written = {k: datetime.fromisoformat(v) for k, v in backfilled(cursor).items()}
    cur = conn.cursor()
    cur.execute(
        "select b.id, b.legislative_session_id::text, b.updated_at"
        " from os.opencivicdata_bill b join os.opencivicdata_legislativesession s"
        " on s.id = b.legislative_session_id"
        " where s.jurisdiction_id = %s and b.updated_at > %s::timestamptz"
        " union all"
        " select v.bill_id, v.legislative_session_id::text, v.updated_at"
        " from os.opencivicdata_voteevent v join os.opencivicdata_legislativesession s"
        " on s.id = v.legislative_session_id"
        " where s.jurisdiction_id = %s and v.updated_at > %s::timestamptz",
        (j.id, since, j.id, since),
    )
    bills: set[str] = set()
    sessions: set[str] = set()
    newest: datetime | None = None
    for bill_id, session_id, updated_at in cur.fetchall():
        newest = updated_at if newest is None or updated_at > newest else newest
        if session_id in written and updated_at <= written[session_id]:
            continue
        if bill_id is not None:
            bills.add(bill_id)
        sessions.add(session_id)
    value = dict(cursor.value)
    if newest is not None:
        value["updated_at"] = newest.isoformat()
        # A watermark the cursor has passed can never match a row this query reads again.
        kept = {k: v for k, v in backfilled(cursor).items() if datetime.fromisoformat(v) > newest}
        if kept:
            value[BACKFILLED] = kept
        else:
            value.pop(BACKFILLED, None)
    return bills, sessions, Cursor(value)


def backfilled(cursor: Cursor) -> dict[str, str]:
    """{Open States session id: the newest `updated_at` a past-session backfill wrote}."""
    found = cursor.value.get(BACKFILLED)
    return {str(k): str(v) for k, v in found.items()} if isinstance(found, dict) else {}


def is_baseline(conn: Any, j: Jurisdiction, cursor: Cursor) -> bool:
    """The first live run of a state whose history the K-03 backfill loaded from the dump: no
    live cursor yet, and a finished Open States backfill run (decision 0043).

    Such a run compares the live scraper's own output with rows the upstream Open States
    servers produced months earlier: other os ids (every import gives a new object a random
    id), and possibly other action wording or vote counts from another scraper version. Any
    difference would read as news about history, so this run is a baseline: it writes every
    bill like a backfill, with no events (AGENTS.md rule 5), and saves the cursor. Later runs
    read the same live os database, whose ids stay stable from import to import."""
    if cursor.value.get("updated_at"):
        return False
    cur = conn.cursor()
    # A past-session backfill (decision 0380) is not the dump's history: it wrote one closed
    # session, and the live run skips that session's rows.
    cur.execute(
        "select exists (select 1 from ingest.runs where adapter = %s and jurisdiction_id = %s"
        " and kind = 'backfill' and status in ('succeeded', 'partial')"
        " and not coalesce(counts ? 'past_session', false))",
        (SOURCE, j.id),
    )
    (found,) = cur.fetchone()
    conn.commit()
    return bool(found)


def fill_session_dates(target: Any, j: Jurisdiction, group: Group) -> int:
    """Fill the empty start and end dates of the group's stored sessions from the os rows
    (decision 0107). A session another source created first (the Washington fast adapter's
    biennium) has no dates, and ensure_session leaves an existing row alone. A date already
    stored is kept. Returns the rows changed; the caller commits."""
    cur = target.cursor()
    return sum(
        committer.set_session_dates(cur, j.id, ident, start, end, fill_only=True)
        for ident, start, end in session_dates(group)
    )


def live_state(
    source: Any, target: Any, j: Jurisdiction, store: RawStore, scrape_dir: Path
) -> dict[str, Any]:
    cursor = load_cursor(target, SOURCE, j.id)
    baseline = is_baseline(target, j, cursor)
    # A baseline is logged as a backfill run: it writes no events (rule 5). `due` counts only
    # live runs, so the first live run follows at the next hourly pass.
    kind: RunKind = "backfill" if baseline else "live"
    seeded = bool(cursor.value.get(VERSIONS_SEEDED))
    sponsors_seeded = bool(cursor.value.get(SPONSORS_SEEDED))
    run_id = start_run(target, SOURCE, j.id, kind)
    counts: Counter[str] = Counter()
    if baseline:
        counts["baseline"] = 1
    errors: list[dict[str, str]] = []
    status = "failed"
    try:
        raw_object_id = store_scrape(target, store, run_id, j, scrape_dir)
        bills, sessions, next_cursor = changed_since(source, j, cursor)
        counts["os_changed_bills"] = len(bills)
        orgs = read_orgs(source, j.id)
        names = {
            o.classification: o.name
            for o in orgs.values()
            if o.classification in ("lower", "upper", "legislature")
        }
        ensure_jurisdiction(target, j, names)
        target.commit()
        groups = read_groups(source, j)
        for group in groups:
            if not sessions & {os_id for os_id, _ in group.os_sessions}:
                continue
            read = read_session(
                source,
                j,
                orgs,
                group,
                bill_ids=None if baseline else bills,
                all_groups=groups,
            )
            # Casts that name no one, left out by the reader (K-338, decision 0410).
            counts["os_casts_not_names"] += read.os_counts.get("casts_not_names", 0)
            ensure_session(target, j, group)
            fill_session_dates(target, j, group)
            target.commit()
            for snap in read.bills:
                if not bills & {snap.source_key, *snap.other_source_keys}:
                    continue
                try:
                    done = commit_snapshot(
                        target,
                        snap,
                        run_id=run_id,
                        run_kind=kind,
                        raw_object_id=raw_object_id,
                        timezone=j.timezone,
                        quiet_versions=not seeded,
                    )
                except Exception as exc:  # one bad bill must not stop the run
                    target.rollback()
                    counts["errors"] += 1
                    counts["commit_errors"] += 1
                    if len(errors) < MAX_LOGGED_ERRORS:
                        errors.append({"os_id": snap.source_key, "reason": f"{exc!r}"})
                    continue
                counts["bills"] += 1
                if not done.changed:
                    counts["unchanged"] += 1
                else:
                    counts["inserted" if done.is_new else "updated"] += 1
                counts["events"] += done.recorded
            counts["loose_votes_written"] += write_loose_votes(
                target,
                read.loose_votes,
                jurisdiction_id=j.id,
                session_identifier=group.numbering.identifier,
                committees=read.loose_committees,
                run_id=run_id,
                raw_object_id=raw_object_id,
            )
            target.commit()
            # Only rows this run changed: an old unreadable row was logged when it changed.
            fresh = [e for e in read.errors if not e.os_id or e.os_id in bills]
            counts["errors"] += len(fresh)
            for e in fresh:
                if len(errors) < MAX_LOGGED_ERRORS:
                    errors.append({"os_id": e.os_id, "reason": e.reason})
        if bills or _relink_needed(target, j.id, cursor.value.get("relinked_at")):
            counts["casts_relinked"] += relink_live_casts(source, target, j)
            counts["sponsors_relinked"] += relink_live_sponsors(source, target, j)
            counts["action_committees_relinked"] += relink_live_committees(
                source, target, j, run_id
            )
            next_cursor = Cursor(
                {**next_cursor.value, "relinked_at": datetime.now(UTC).isoformat()}
            )
        status = "partial" if counts["errors"] else "succeeded"
        # A row the reader cannot read fails the same way next time, and its raw payload is
        # stored, so it does not hold the cursor. A bill that failed to commit does.
        if not counts["commit_errors"]:
            if not seeded:
                # A baseline wrote every bill; otherwise the other bills get theirs now.
                seed = {} if baseline else seed_live_versions(source, target, j, raw_object_id)
                counts["versions_seeded_bills"] += seed.get("updated", 0)
                # The baseline and the seed are backfill runs, which queue no text job. Text
                # jobs write no events or deliveries (rule 5 holds), so queue them now for every
                # version of the state that has no text, at the history priority (0046).
                counts["text_jobs_queued"] += queue_text(target, due_versions(target, j.id, None))
                if not seed.get("errors"):
                    next_cursor = Cursor({**next_cursor.value, VERSIONS_SEEDED: True})
            if not sponsors_seeded:
                # Bills stored before the reader read sponsorships (decision 0102) get their
                # sponsors now, quietly, not when they next change upstream. A baseline wrote
                # every bill with its sponsors already.
                seed = {} if baseline else seed_live_sponsors(source, target, j, raw_object_id)
                counts["sponsors_seeded_bills"] += seed.get("updated", 0)
                if not seed.get("errors"):
                    next_cursor = Cursor({**next_cursor.value, SPONSORS_SEEDED: True})
            save_cursor(target, SOURCE, j.id, next_cursor)
    except Exception as exc:
        target.rollback()
        errors.append({"os_id": "", "reason": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        finish_run(target, run_id, status, dict(counts), errors)
    return {"run_id": run_id, "status": status, **counts}


class NotPastSession(ValueError):
    """The named session is unknown, or has not ended (decision 0380)."""


def past_os_session(conn: Any, j: Jurisdiction, identifier: str, today: date) -> str:
    """The Open States id of the state's session `identifier`, which must have ended before
    `today` (the state's own date). A session with no end date, or one still going, is refused:
    its rows are news, and only a live run may write them."""
    cur = conn.cursor()
    cur.execute(
        "select id::text, end_date from os.opencivicdata_legislativesession"
        " where jurisdiction_id = %s and identifier = %s",
        (j.id, identifier),
    )
    rows = cur.fetchall()
    if len(rows) != 1:
        raise NotPastSession(f"openstates {j.abbr}: no session {identifier!r} in os")
    os_id, end = rows[0]
    _require_ended(j, identifier, end, today)
    return str(os_id)


def _require_ended(j: Jurisdiction, identifier: str, end: object, today: date) -> None:
    try:
        ended = date.fromisoformat(str(end or "")[:10])
    except ValueError:
        raise NotPastSession(
            f"openstates {j.abbr} {identifier}: no end date, so not a past session"
        ) from None
    if ended >= today:
        raise NotPastSession(
            f"openstates {j.abbr} {identifier}: ends {ended}; a live run writes it, not a backfill"
        )


def check_past_session(
    source: Any, target: Any, j: Jurisdiction, identifier: str, today: date
) -> None:
    """Before the scrape (`check-session`): the session must have ended before `today`.

    `os` holds a session only once a scrape has imported it, and a past session whose history
    came from the K-03 dump was never scraped into `os`. So when `os` has no such session, the
    end date comes from `core.sessions`, which the dump load filled (decision 0380). After the
    scrape, `past_session_state` still requires the session in `os`.
    """
    try:
        past_os_session(source, j, identifier, today)
        return
    except NotPastSession as exc:
        if "no session" not in str(exc):
            raise
    cur = target.cursor()
    cur.execute(
        "select end_date from core.sessions where jurisdiction_id = %s and identifier = %s",
        (j.id, identifier),
    )
    rows = cur.fetchall()
    if len(rows) != 1:
        raise NotPastSession(
            f"openstates {j.abbr}: no session {identifier!r} in os or core.sessions"
        )
    _require_ended(j, identifier, rows[0][0], today)


def past_session_state(
    source: Any,
    target: Any,
    j: Jurisdiction,
    store: RawStore,
    scrape_dir: Path,
    identifier: str,
    today: date | None = None,
) -> dict[str, Any]:
    """Write one past session of the state, as the scraper image just scraped it into `os`
    (`scheduled-run.sh <state> --session <id>`), to core as a backfill run (decision 0380):
    no events and no deliveries (rule 5), the scrape output stored first (rule 3), and each
    bill through the shared committer, so `changed_at` moves only with `content_hash` (rule
    4), a re-keyed roll call with the same counts keeps its row, and one whose counts changed
    is a new vote while the stored one gets `removed_at` (decisions 0043 and 0376).

    Every bill of the session is read, not only rows past the cursor: the scrape rewrote them
    all, and a bill whose snapshot is unchanged writes nothing. Before any bill is written, the
    cursor records the newest `updated_at` of the session's bills and votes; the live run skips
    the session's rows up to it (`changed_since`), so it never announces them, even when this
    run stops halfway. The cursor's own `updated_at` is left alone: a current-session row the
    scrape did not touch is still the live run's to announce."""
    today = today or datetime.now(ZoneInfo(j.timezone)).date()
    os_session = past_os_session(source, j, identifier, today)
    run_id = start_run(target, SOURCE, j.id, "backfill")
    counts: Counter[str] = Counter({"past_session": 1})
    errors: list[dict[str, str]] = []
    status = "failed"
    try:
        raw_object_id = store_scrape(target, store, run_id, j, scrape_dir)
        cur = source.cursor()
        cur.execute(
            "select max(t) from (select max(updated_at) t from os.opencivicdata_bill"
            " where legislative_session_id = %s union all select max(updated_at)"
            " from os.opencivicdata_voteevent where legislative_session_id = %s) x",
            (os_session, os_session),
        )
        (newest,) = cur.fetchone()
        cur.execute(
            "select id from os.opencivicdata_bill where legislative_session_id = %s",
            (os_session,),
        )
        keys = {r[0] for r in cur.fetchall()}
        counts["os_bills"] = len(keys)
        cursor = load_cursor(target, SOURCE, j.id)
        since = datetime.fromisoformat(str(cursor.value.get("updated_at") or EPOCH))
        # Rows at or before the live cursor are never read again; only newer ones need a mark.
        if newest is not None and newest > since:
            marks = backfilled(cursor)
            if os_session not in marks or datetime.fromisoformat(marks[os_session]) < newest:
                marks[os_session] = newest.isoformat()
            save_cursor(target, SOURCE, j.id, Cursor({**cursor.value, BACKFILLED: marks}))
        orgs = read_orgs(source, j.id)
        names = {
            o.classification: o.name
            for o in orgs.values()
            if o.classification in ("lower", "upper", "legislature")
        }
        ensure_jurisdiction(target, j, names)
        target.commit()
        for group in read_groups(source, j):
            if os_session not in {os_id for os_id, _ in group.os_sessions}:
                continue
            read = read_session(source, j, orgs, group)
            # Casts that name no one, left out by the reader (K-338, decision 0410).
            counts["os_casts_not_names"] += read.os_counts.get("casts_not_names", 0)
            ensure_session(target, j, group)
            fill_session_dates(target, j, group)
            target.commit()
            for snap in read.bills:
                if not keys & {snap.source_key, *snap.other_source_keys}:
                    continue
                try:
                    done = commit_snapshot(
                        target,
                        snap,
                        run_id=run_id,
                        run_kind="backfill",
                        raw_object_id=raw_object_id,
                        timezone=j.timezone,
                    )
                except Exception as exc:  # one bad bill must not stop the run
                    target.rollback()
                    counts["errors"] += 1
                    counts["commit_errors"] += 1
                    if len(errors) < MAX_LOGGED_ERRORS:
                        errors.append({"os_id": snap.source_key, "reason": f"{exc!r}"})
                    continue
                counts["bills"] += 1
                if not done.changed:
                    counts["unchanged"] += 1
                else:
                    counts["inserted" if done.is_new else "updated"] += 1
            # Votes on no bill write no events in any run (write_loose_votes).
            counts["loose_votes_written"] += write_loose_votes(
                target,
                read.loose_votes,
                jurisdiction_id=j.id,
                session_identifier=group.numbering.identifier,
                committees=read.loose_committees,
                run_id=run_id,
                raw_object_id=raw_object_id,
            )
            target.commit()
            fresh = [e for e in read.errors if not e.os_id or e.os_id in keys]
            counts["errors"] += len(fresh)
            for e in fresh:
                if len(errors) < MAX_LOGGED_ERRORS:
                    errors.append({"os_id": e.os_id, "reason": e.reason})
        counts["casts_relinked"] += relink_live_casts(source, target, j)
        status = "partial" if counts["errors"] else "succeeded"
    except Exception as exc:
        target.rollback()
        errors.append({"os_id": "", "reason": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        finish_run(target, run_id, status, dict(counts), errors)
    return {"run_id": run_id, "status": status, "session": identifier, **counts}


RELINK_BATCH = 500
BACKFILLED = "backfilled"  # ingest.cursors key (decision 0380)
VERSIONS_SEEDED = "versions_seeded"  # ingest.cursors key (decision 0057)
SPONSORS_SEEDED = "sponsors_seeded"  # ingest.cursors key (decision 0102)


def seed_live_versions(
    source: Any, target: Any, j: Jurisdiction, raw_object_id: int
) -> dict[str, int]:
    """Give the state's stored Open States bills that have no version yet the versions the live
    `os` tables list (decision 0057), in a run of its own logged as a backfill: it records no
    events (rule 5). A bill that has not changed upstream is not read by a live run, so it would
    otherwise get its versions only when it next changes, as news about old versions.

    Reads only the Open States sessions that hold such a bill, and writes a bill only when the
    source lists a version for it. Returns the run's counts."""
    return _seed_live(
        source,
        target,
        j,
        raw_object_id,
        "not exists (select 1 from core.bill_versions v where v.bill_id = b.id)",
        lambda snap: bool(snap.versions),
        "versions_seed",
    )


def seed_live_sponsors(
    source: Any, target: Any, j: Jurisdiction, raw_object_id: int
) -> dict[str, int]:
    """Give the state's stored Open States bills that have no sponsor yet the sponsors the live
    `os` tables list (decision 0102), the same way `seed_live_versions` gives versions: once,
    in a backfill run that records no events. A live run reads only bills that changed
    upstream, so a bill stored before the reader read sponsorships would otherwise stay
    without sponsors until it next changes. Returns the run's counts."""
    return _seed_live(
        source,
        target,
        j,
        raw_object_id,
        "not exists (select 1 from core.bill_sponsors x where x.bill_id = b.id)",
        lambda snap: bool(snap.sponsors),
        "sponsors_seed",
    )


def _seed_live(
    source: Any,
    target: Any,
    j: Jurisdiction,
    raw_object_id: int,
    missing: str,
    wanted: Callable[[Any], bool],
    tag: str,
) -> dict[str, int]:
    """Rewrite, as a backfill run, the state's stored Open States bills that match the SQL
    condition `missing` on `b` and whose live snapshot passes `wanted`."""
    cur = target.cursor()
    cur.execute(
        "select s.source_key from core.bill_source_ids s join core.bills b on b.id = s.bill_id"
        f" where s.source = %s and b.jurisdiction_id = %s and {missing}",
        (SOURCE, j.id),
    )
    keys = {r[0] for r in cur.fetchall()}
    target.commit()
    counts: Counter[str] = Counter()
    if not keys:
        return dict(counts)
    src = source.cursor()
    src.execute(
        "select distinct legislative_session_id::text from os.opencivicdata_bill"
        " where id = any(%s)",
        (sorted(keys),),
    )
    sessions = {r[0] for r in src.fetchall()}
    run_id = start_run(target, SOURCE, j.id, "backfill")
    errors: list[dict[str, str]] = []
    status = "failed"
    try:
        orgs = read_orgs(source, j.id)
        groups = read_groups(source, j)
        for group in groups:
            if not sessions & {os_id for os_id, _ in group.os_sessions}:
                continue
            read = read_session(
                source,
                j,
                orgs,
                group,
                bill_ids=keys,
                all_groups=groups,
            )
            ensure_session(target, j, group)
            fill_session_dates(target, j, group)
            target.commit()
            for snap in read.bills:
                if not wanted(snap) or not keys & {snap.source_key, *snap.other_source_keys}:
                    continue
                try:
                    done = commit_snapshot(
                        target,
                        snap,
                        run_id=run_id,
                        run_kind="backfill",
                        raw_object_id=raw_object_id,
                        timezone=j.timezone,
                    )
                except Exception as exc:  # one bad bill must not stop the run
                    target.rollback()
                    counts["errors"] += 1
                    if len(errors) < MAX_LOGGED_ERRORS:
                        errors.append({"os_id": snap.source_key, "reason": f"{exc!r}"})
                    continue
                counts["updated" if done.changed else "unchanged"] += 1
        status = "partial" if counts["errors"] else "succeeded"
    except Exception as exc:
        target.rollback()
        errors.append({"os_id": "", "reason": f"{type(exc).__name__}: {exc}"})
        raise
    finally:
        finish_run(target, run_id, status, {tag: 1, **counts}, errors)
    return dict(counts)


def _relink_needed(target: Any, jurisdiction_id: str, since_iso: str | None) -> bool:
    """True when no relink watermark exists yet, or people/committees for this jurisdiction
    changed since the last relink sweep."""
    if not since_iso:
        return True
    cur = target.cursor()
    cur.execute(
        "select exists("
        "  select 1 from ingest.runs"
        "  where adapter in ('openstates-people', 'openstates-people-committees',"
        "    'openstates-people-retired')"
        "    and finished_at > %s::timestamptz"
        ") or exists("
        "  select 1 from core.people p join core.person_roles r on r.person_id = p.id"
        "  join core.chambers c on c.id = r.chamber_id"
        "  where c.jurisdiction_id = %s and p.updated_at > %s::timestamptz"
        ")",
        (since_iso, jurisdiction_id, since_iso),
    )
    row = cur.fetchone()
    return bool(row and row[0])


def relink_live_sponsors(source: Any, target: Any, j: Jurisdiction) -> int:
    """Link this state's stored Open States sponsors that have no person (decision 0102), with
    no events, as `relink_live_casts` does for casts: a legislator imported after a bill was
    stored would otherwise reach it only when the bill next changes upstream. Uses the
    sponsorship's Open States person id from the live `os` tables first, then a name only one
    member of the bill's session has (`link_sponsors`). Returns the rows linked."""
    cur = target.cursor()
    cur.execute(
        "select bs.id, s.source_key, bs.name_raw from core.bill_sponsors bs"
        " join core.bill_source_ids s on s.bill_id = bs.bill_id and s.source = %s"
        " join core.bills b on b.id = bs.bill_id"
        " where b.jurisdiction_id = %s and bs.person_id is null",
        (SOURCE, j.id),
    )
    rows = cur.fetchall()
    target.commit()
    by_key: dict[tuple[str, str], list[Any]] = {}
    for row_id, key, name in rows:
        by_key.setdefault((key, name), []).append(row_id)
    keys = sorted({key for key, _ in by_key})
    by_ocd: list[tuple[Any, str]] = []
    for i in range(0, len(keys), RELINK_BATCH):
        src = source.cursor()
        src.execute(
            "select bill_id, name, person_id from os.opencivicdata_billsponsorship"
            " where bill_id = any(%s) and person_id is not null",
            (keys[i : i + RELINK_BATCH],),
        )
        for bill_key, name, person in src.fetchall():
            for row_id in by_key.get((bill_key, normalize_text(name or "")), []):
                by_ocd.append((row_id, person))
    linked = committer.link_sponsors(target.cursor(), j.id, by_ocd)["linked"]
    target.commit()
    return linked


def relink_live_committees(source: Any, target: Any, j: Jurisdiction, run_id: int) -> int:
    """Give this state's stored Open States actions that have no committee the committee the
    live `os` tables name for them (decision 0118): the action's own committee organization,
    or the one committee among its related entities. In place, with no events and no move of
    `changed_at`, as `relink_live_sponsors` does for sponsors: a bill that has not changed
    upstream is not read again by a live run. An action is found by its bill's Open States id
    and its action hash; a hash one bill holds twice with two committees is left alone. A bill
    that a primary source other than Open States holds (every Washington bill; an Illinois bill
    once the Illinois adapter has taken it over, decision 0188) is skipped: that adapter names
    the committees of the actions it owns. Returns the actions linked."""
    primary = primary_source(j.id)
    other = primary if primary not in (None, SOURCE) else None
    cur = target.cursor()
    cur.execute(
        "select a.id, s.source_key, a.action_hash from core.bill_actions a"
        " join core.bill_source_ids s on s.bill_id = a.bill_id and s.source = %s"
        " join core.bills b on b.id = a.bill_id"
        " where b.jurisdiction_id = %s and a.committee_id is null and a.removed_at is null"
        " and not exists (select 1 from core.bill_source_ids p where p.bill_id = a.bill_id"
        " and p.source = %s)",
        (SOURCE, j.id, other),
    )
    stored: dict[tuple[str, bytes], list[Any]] = {}
    for action_id, key, h in cur.fetchall():
        stored.setdefault((key, bytes(h)), []).append(action_id)
    target.commit()
    if not stored:
        return 0
    chambers = _Chambers(j, read_orgs(source, j.id))
    keys = sorted({key for key, _ in stored})
    committees: dict[str, CommitteeSnap] = {}
    links: list[tuple[Any, str]] = []
    for i in range(0, len(keys), RELINK_BATCH):
        src = source.cursor()
        src.execute(
            f"select a.bill_id, a.date, a.description, a.organization_id, ({ACTION_COMMITTEE})"
            " from os.opencivicdata_billaction a where a.bill_id = any(%s)",
            (keys[i : i + RELINK_BATCH],),
        )
        # Every source occurrence of each stored hash, with the committee it names or None.
        found: dict[tuple[str, bytes], set[str | None]] = {}
        for bill_key, raw_date, description, org_id, related in src.fetchall():
            try:
                acted_on, _ = parse_os_date(raw_date, j.timezone)
            except ValueError:
                continue
            chamber_id, _, own = chambers.of(org_id)
            h = action_hash(acted_on, chamber_id, normalize_text(description))
            if (bill_key, h) in stored:
                committee = action_committee(chambers, own, related, committees)
                found.setdefault((bill_key, h), set()).add(committee)
        for key, named in found.items():
            # The hash does not tell repeated same-day actions apart, so link only when every
            # occurrence names the same one committee: none is given another's.
            if len(named) == 1 and (only := next(iter(named))) is not None:
                links.extend((action_id, only) for action_id in stored[key])
    if not links:
        return 0
    wanted = {k for _, k in links}
    linked = committer.link_action_committee_keys(
        target.cursor(), j.id, [c for k, c in committees.items() if k in wanted], links, run_id
    )
    target.commit()
    return linked


def relink_live_casts(source: Any, target: Any, j: Jurisdiction) -> int:
    """Link this state's stored Open States casts that have no person, or no party, to the
    legislators core now holds (decision 0053). A bill that has not changed upstream is not
    read again by a live run, so a legislator imported after its roll call would otherwise
    never reach it. Reads the voters from the live `os` tables by vote id; writes only casts."""
    cur = target.cursor()
    cur.execute(
        "select distinct v.source_key from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " join core.sessions s on s.id = v.session_id"
        " where s.jurisdiction_id = %s and v.source_key like %s"
        " and (c.person_id is null or c.party_at_vote is null)",
        (j.id, "ocd-vote/%"),
    )
    keys = sorted(r[0] for r in cur.fetchall())
    target.commit()
    changed = 0
    for i in range(0, len(keys), RELINK_BATCH):
        batch = keys[i : i + RELINK_BATCH]
        src = source.cursor()
        src.execute(
            "select vote_event_id, voter_name, option, voter_id from os.opencivicdata_personvote"
            " where vote_event_id = any(%s) order by vote_event_id, voter_name, id",
            (batch,),
        )
        casts: dict[str, list[CastSnap]] = {}
        for vote_id, name, option, voter_id in src.fetchall():
            position = POSITIONS.get(option)
            if position is None:
                continue
            casts.setdefault(vote_id, []).append(
                CastSnap(name_raw=normalize_text(name), position=position, ocd_person_id=voter_id)
            )
        changed += relink_casts(target.cursor(), list(casts.items()))
        target.commit()
    return changed


def waits_for_merge(conn: Any, j: Jurisdiction) -> bool:
    """A state whose bills carry over within a term (decision 0389) is not read until
    `python -m kestrel_ingest.merge_carryover` has merged its stored copies: a live run on two
    copies would write the merged history to one and announce what only the other held."""
    if j.abbr not in TERMS:
        return False
    waiting = not carryover_merged(conn, j.id)
    conn.commit()
    return waiting


def is_due(conn: Any, j: Jurisdiction, now: datetime | None = None) -> bool:
    """A run is due every 6 hours while the state is in session, else daily (spec section 2).
    In session: a core.sessions row of the state has started and has not ended. A session with a
    dated regular child session counts only through its children (decision 0107)."""
    if waits_for_merge(conn, j):
        return False
    now = now or datetime.now(UTC)
    today = now.astimezone(ZoneInfo(j.timezone)).date()
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.sessions s where s.jurisdiction_id = %s"
        " and s.start_date <= %s and (s.end_date is null or s.end_date >= %s)"
        " and not exists (select 1 from core.sessions c where c.parent_id = s.id"
        " and c.kind = 'regular' and c.start_date is not null)),"
        " (select max(started_at) from ingest.runs where adapter = %s and jurisdiction_id = %s"
        " and kind = 'live' and status in ('succeeded', 'partial'))",
        (j.id, today, today, SOURCE, j.id),
    )
    in_session, last = cur.fetchone()
    conn.commit()
    every = IN_SESSION_EVERY if in_session else OUT_OF_SESSION_EVERY
    return last is None or now - last >= every - SLACK


def _store() -> RawStore:
    if os.environ.get("R2_ACCOUNT_ID"):
        return R2RawStore.from_env()
    return LocalRawStore(Path(os.environ.get("KESTREL_RAW_DIR", "data/raw")))


def _urls() -> tuple[str, str]:
    target = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not target:
        db = os.environ.get("KESTREL_DB_NAME", "kestrel")
        target = f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{db}"
    return os.environ.get("OS_DATABASE_URL") or target, target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("due", "run", "check-session"))
    parser.add_argument("--state", required=True, help="two-letter code")
    parser.add_argument("--scrape-dir", type=Path, help="the scraper's JSON output for the state")
    parser.add_argument(
        "--session", help="run: an Open States session that has ended, scraped on its own"
    )
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="run: write --session as a backfill, with no events (decision 0380)",
    )
    args = parser.parse_args(argv)
    if args.command == "check-session":
        if not args.session or args.backfill:
            parser.error("check-session takes --session and no --backfill")
    elif bool(args.session) != args.backfill or (args.backfill and args.command != "run"):
        parser.error("--session and --backfill go together, with run (decision 0380)")
    abbr = args.state.lower()
    if abbr in NOT_RUN:
        parser.error(f"openstates {abbr} is not run live: {NOT_RUN[abbr]} (decision 0014)")
    j = JURISDICTIONS[abbr]
    source_url, target_url = _urls()
    target = connect(target_url)
    try:
        if args.command in ("due", "run") and not args.session and waits_for_merge(target, j):
            print(
                f"openstates {j.abbr}: waiting for python -m kestrel_ingest.merge_carryover"
                f" --state {j.abbr} (decision 0389)",
                flush=True,
            )
            return NOT_DUE
        if args.command == "due":
            due = is_due(target, j)
            print(f"openstates {j.abbr}: {'due' if due else 'not due'}", flush=True)
            return 0 if due else NOT_DUE
        if args.command == "check-session":
            source = connect(source_url)
            source.autocommit = True
            try:
                today = datetime.now(ZoneInfo(j.timezone)).date()
                check_past_session(source, target, j, args.session, today)
            except NotPastSession as exc:
                print(exc, file=sys.stderr, flush=True)
                return 2
            finally:
                source.close()
            print(f"openstates {j.abbr} {args.session}: a past session", flush=True)
            return 0
        if args.scrape_dir is None:
            parser.error("run needs --scrape-dir (the raw payload is stored first, rule 3)")
        source = connect(source_url)
        source.autocommit = True  # read only; no long transaction on os
        try:
            if args.session:
                try:
                    result = past_session_state(
                        source, target, j, _store(), args.scrape_dir, args.session
                    )
                except NotPastSession as exc:
                    print(exc, file=sys.stderr, flush=True)
                    return 2
            else:
                result = live_state(source, target, j, _store(), args.scrape_dir)
        finally:
            source.close()
    finally:
        target.close()
    print(json.dumps({"state": j.abbr, **result}, sort_keys=True, default=str), flush=True)
    if result["status"] == "succeeded":
        return 0
    # A partial past-session run has saved its watermark: the live run skips the session's
    # rows, and the run can be repeated for the bills that failed (scheduled-run.sh).
    return PARTIAL if args.session else 1


if __name__ == "__main__":
    sys.exit(main())
