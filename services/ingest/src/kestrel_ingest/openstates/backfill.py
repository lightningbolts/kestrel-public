"""The first load: Open States `os` tables to core, one backfill run per state (spec section 5).

    python -m kestrel_ingest.openstates.backfill --manifest dump.json [--state wa] [--since 2024]

--since YEAR loads only the sessions that run into that year or later.

--unlinked limits the run to the states in the dump that have Open States vote casts with no
person, and whose legislators core now holds. It is for a state loaded before its legislators
were (decision 0053): its bills are unchanged, so the normalizer writes nothing for them except
the person on each cast (`_relink_casts`).

--missing-versions limits the run to the states in the dump with a stored Open States bill that
has no version while the dump lists one for it: states loaded before the reader read versions
(decision 0057), even when a live run has since given some of their bills versions. Each such
bill now differs from its stored hash only by its versions, so it is rewritten as a backfill,
with no events.

--missing-sponsors does the same for sponsors: the states with a stored Open States bill that
has no sponsor row while the dump lists a sponsorship for it, which are the states loaded
before the reader read sponsors (decision 0102). The rerun writes their sponsors as a backfill,
with no events (decision 0111). Given with --unlinked or --missing-versions, a state any one of
them picks is run.

--misfiled-votes does the same for vote chambers: the states with a stored Open States vote
whose chamber differs from the one its roll-call file names (decision 0335), which are the
states loaded before the reader read that file. Today that is Illinois, whose 103rd General
Assembly Senate roll calls the dump files under the House. The rerun moves each one to its
chamber in place (same source key, so no second copy) and links its casts to that chamber's
members, as a backfill, with no events.

--skip-done leaves out the states that already have a succeeded backfill run from this dump
(the manifest's SHA-256), so a load that was stopped, or moved to another machine, picks up
where it stopped (decision 0086). A state whose run ended 'partial' or 'failed' runs again.

OS_DATABASE_URL (default STAGING_DATABASE_URL) is the database that holds the `os` tables,
which scripts/openstates/restore-dump.sh restores from the dump. DATABASE_URL is the Kestrel
database, as the kestrel_normalizer role. The manifest is the JSON file the restore script
writes; it names the dump's R2 object and SHA-256, which become the run's ingest.raw_objects
row (rule 3).

Bills go through the shared normalizer, `kestrel_ingest.pipeline.commit` (decision 0008), as
a 'backfill' run: it writes no events and no deliveries (rule 5). Up to BATCH bills commit
together in one transaction (decision 0105); when a bill in a batch fails, the batch is rolled
back and written again one bill per transaction, so only that bill is retried or logged. A
second run over the same dump writes nothing but the run log (rule 4).

In a state the live runner already scrapes, the bills core holds as the live runner last wrote
them are kept as they are: they are newer than the dump (counted as `kept_live`, decision
0043). They are found by bill identity (rule 6), since the dump's Open States ids differ from
the live database's.

--jobs N loads N states at once, each in its own process with its own two connections
(decision 0075); the largest states start first. --session-workers M writes M sessions of each
state at once, each on one more connection (decision 0106), so a load holds up to N x M
connections to DATABASE_URL besides its first one per state. One bill that keeps failing on a
statement timeout, a lock timeout, a deadlock, or a serialization failure is retried with
backoff, then logged as an error while the state goes on (its run ends 'partial'). A state that
fails outright does not stop the others, and that includes a state that cannot connect. A connect
waits out a full session-mode pooler (EMAXCONNSESSION) for up to an hour. A state that failed or
skipped a bill runs once more, which writes the bills it skipped; if any state is still
incomplete, the command exits 1.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import (
    FIRST_COMPLETED,
    Future,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    as_completed,
    wait,
)
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kestrel_ingest.db import connect
from kestrel_ingest.openstates.jurisdictions import BY_ID, JURISDICTIONS, Jurisdiction
from kestrel_ingest.openstates.numbering import year_numbers_own_bills
from kestrel_ingest.openstates.source import (
    SOURCE,
    Group,
    iter_sessions,
    read_orgs,
    scrape_url,
    vote_file_chamber,
    vote_file_chamber_states,
)
from kestrel_ingest.pipeline import run_guard
from kestrel_ingest.pipeline.commit import commit_snapshot, write_loose_votes, write_snapshot
from kestrel_ingest.snapshot import BillSnapshot

if TYPE_CHECKING:
    from kestrel_ingest.pipeline.commit import CommitResult

MAX_LOGGED_ERRORS = 200

# SQLSTATEs worth retrying: statement timeout, lock timeout, deadlock, serialization failure.
TRANSIENT = frozenset({"57014", "55P03", "40P01", "40001"})
RETRIES = 4
# A state stops after this many bills in a row fail: the cause is not one bill.
MAX_FAILURES_IN_A_ROW = 25
# Bills written in one transaction (decision 0105).
BATCH = 25

# SIGTERM (k03.sh stop) sets this; the load stops before its next bill or commit and closes
# its run as failed. Python's default SIGTERM ends the process at once, with no `finally`, and
# left runs 'running' (decision 0136).
_stop = threading.Event()


class Stopped(BaseException):
    """The load was asked to stop. A BaseException, so the per-bill retries pass it through."""


def _on_term(signum: int, frame: Any) -> None:
    _stop.set()


def _check_stop() -> None:
    if _stop.is_set():
        raise Stopped("SIGTERM: the load was stopped")


def _stop_on_term() -> None:
    """Install the SIGTERM handler (only the main thread may)."""
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _on_term)


def sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE of a pg8000 database error, or None."""
    arg = exc.args[0] if exc.args else None
    code = arg.get("C") if isinstance(arg, dict) else None
    return code if isinstance(code, str) else None


def with_retries(
    conn: Any,
    write: Callable[[], Any],
    *,
    retries: int = RETRIES,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """Run `write`, a whole transaction, again after a transient error (TRANSIENT), rolled back
    and after a backoff of 5, 10, 20, 40 seconds. Any other error, or the last transient one,
    is raised after the rollback."""
    for attempt in range(retries + 1):
        try:
            return write()
        except Exception as exc:
            conn.rollback()
            if sqlstate(exc) not in TRANSIENT or attempt == retries:
                raise
            sleep(min(60.0, 5.0 * 2**attempt))
    raise AssertionError("unreachable")


# How long a connect waits out a full pooler. Session-mode Supavisor refuses a client past its
# pool size, and the text workers on two machines reconnect every few seconds, so a slot opens
# often but briefly: retry soon, for a long time.
CONNECT_WAIT = 3600.0
CONNECT_RETRY_EVERY = 5.0


def pooler_full(exc: BaseException) -> bool:
    """True for the pooler's refusal when every session-mode client slot is taken."""
    arg = exc.args[0] if exc.args else None
    message = arg.get("M", "") if isinstance(arg, dict) else str(arg or "")
    return "EMAXCONNSESSION" in message or "max clients reached" in message


def connect_waiting(
    url: str,
    *,
    connect: Callable[[str], Any] = connect,
    sleep: Callable[[float], None] = time.sleep,
    wait: float = CONNECT_WAIT,
) -> Any:
    """Connect, waiting up to `wait` seconds while the pooler is full. Any other error, or a
    pooler still full at the end, is raised."""
    waited = 0.0
    while True:
        try:
            return connect(url)
        except Exception as exc:
            if not pooler_full(exc) or waited >= wait:
                raise
            sleep(CONNECT_RETRY_EVERY)
            waited += CONNECT_RETRY_EVERY


@dataclass(frozen=True)
class DumpManifest:
    url: str
    sha256: str  # hex
    bytes: int
    object_key: str  # R2 key of the dump
    fetched_at: str  # ISO time

    @classmethod
    def load(cls, path: Path) -> DumpManifest:
        data = json.loads(path.read_text())
        return cls(**{k: data[k] for k in cls.__dataclass_fields__})


@dataclass(frozen=True)
class Run:
    id: int
    raw_object_id: int  # the dump's ingest.raw_objects row


def _one(conn: Any, sql: str, *params: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, params)
    row = cur.fetchone()
    return None if row is None else row[0]


def code_version() -> str:
    env = os.environ.get("KESTREL_CODE_VERSION")
    if env:
        return env
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def ensure_jurisdiction(conn: Any, j: Jurisdiction, chamber_names: dict[str, str]) -> None:
    conn.cursor().execute(
        "insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name)"
        " values (%s, %s, %s, %s, %s, %s, %s) on conflict (id) do nothing",
        (j.id, j.kind, j.name, j.abbr, j.fips, j.timezone, j.legislature_name),
    )
    # (id suffix, kind, member title, Open States organization classification)
    if j.unicameral:
        chambers = [(j.one_house_suffix, "unicameral", j.upper_title, "legislature")]
    else:
        assert j.lower_title is not None
        chambers = [
            ("lower", "lower", j.lower_title, "lower"),
            ("upper", "upper", j.upper_title, "upper"),
            ("joint", "joint", "Legislator", "joint"),
        ]
    defaults = {
        "lower": "House",
        "upper": "Senate",
        "legislature": j.legislature_name,
        "joint": "Joint Session",
    }
    for suffix, kind, title, os_class in chambers:
        conn.cursor().execute(
            "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
            " values (%s, %s, %s, %s, %s) on conflict do nothing",
            (
                f"{j.abbr}-{suffix}",
                j.id,
                kind,
                chamber_names.get(os_class, defaults[os_class]),
                title,
            ),
        )


def _date_or_none(text: str) -> str | None:
    return text if len(text) == 10 else None


def ensure_session(conn: Any, j: Jurisdiction, group: Group) -> str:
    n = group.numbering
    starts = [s.start_date for _, s in group.os_sessions if len(s.start_date) == 10]
    ends = [s.end_date for _, s in group.os_sessions if len(s.end_date) == 10]
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, %s, true, %s::date, %s::date)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (j.id, n.identifier, n.name, n.kind, min(starts, default=None), max(ends, default=None)),
    )
    session_id = str(
        _one(
            conn,
            "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
            j.id,
            n.identifier,
        )
    )
    # An Open States session folded into another numbering session (a Washington special
    # session) is kept as a child session for display. A term state's year (decision 0389)
    # still numbers its own resolutions, and a year row stored on its own before the rule is
    # moved under its term.
    numbers_own = year_numbers_own_bills(j.abbr)
    for _, s in group.os_sessions:
        if s.identifier == n.identifier:
            continue
        conn.cursor().execute(
            "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
            " bill_numbering, start_date, end_date) values (%s, %s, %s, %s, %s, %s,"
            " %s::date, %s::date) on conflict (jurisdiction_id, identifier) do "
            + (
                "update set parent_id = excluded.parent_id where sessions.parent_id is null"
                if numbers_own
                else "nothing"
            ),
            (
                j.id,
                session_id,
                s.identifier,
                s.name,
                "special" if s.classification == "special" else "regular",
                numbers_own,
                _date_or_none(s.start_date),
                _date_or_none(s.end_date),
            ),
        )
    return session_id


def start_run(conn: Any, j: Jurisdiction, manifest: DumpManifest, version: str) -> Run:
    run_id = _one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version)"
        " values (%s, %s, 'backfill', %s) returning id",
        SOURCE,
        j.id,
        version,
    )
    raw_id = _one(
        conn,
        "insert into ingest.raw_objects (run_id, source, url, fetched_at, http_status,"
        " media_type, bytes, sha256, object_key) values (%s, %s, %s, %s::timestamptz, 200,"
        " 'application/vnd.postgresql.custom-dump', %s, decode(%s, 'hex'), %s) returning id",
        run_id,
        SOURCE,
        manifest.url,
        manifest.fetched_at,
        manifest.bytes,
        manifest.sha256,
        manifest.object_key,
    )
    conn.commit()
    return Run(id=int(run_id), raw_object_id=int(raw_id))


def has_live_runs(conn: Any, j: Jurisdiction) -> bool:
    """True when the Open States live runner (K-06) has already written this state: a live
    run, or a stored live scrape (a baseline run is logged as a backfill, decision 0043)."""
    found = bool(
        _one(
            conn,
            "select exists (select 1 from ingest.runs where adapter = %s and jurisdiction_id = %s"
            " and kind = 'live') or exists (select 1 from ingest.raw_objects where source = %s"
            " and url = %s)",
            SOURCE,
            j.id,
            SOURCE,
            scrape_url(j.abbr),
        )
    )
    conn.commit()
    return found


def written_live(conn: Any, j: Jurisdiction, snap: BillSnapshot) -> bool:
    """True when core already holds this bill as the live runner last wrote it. Called only for
    a state with live runs, where that copy came from a scrape newer than the dump.

    The bill is found by its identity (AGENTS.md rule 6: jurisdiction, two-year session, and
    the chamber's bill type and base number), the way the committer finds it, never by Open
    States id: each Open States import gives a new object a random id, so the dump and the
    live database name one bill with different ids.

    The stored bill row stays locked (`for update`) until the caller's transaction ends, so a
    live run cannot write it between this check and the backfill's commit."""
    found = _one(
        conn,
        "select r.source = %s and r.url = %s from core.bills b"
        " join core.sessions s on s.id = b.session_id"
        " left join ingest.raw_objects r on r.id = b.raw_object_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s for update of b",
        SOURCE,
        scrape_url(j.abbr),
        snap.jurisdiction_id,
        snap.session_identifier,
        snap.bill_type,
        snap.base_number,
    )
    return bool(found)


def backfill_state(
    source: Any,
    target: Any,
    j: Jurisdiction,
    manifest: DumpManifest,
    version: str,
    since: int | None = None,
    batch: int = BATCH,
    session_workers: int = 1,
    connect_target: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    # A state the live runner already scrapes (Oregon) has bills in core that are newer than
    # the dump. Rewriting them from the dump would roll them back and mark their newer actions
    # removed, so the backfill keeps them and loads only the bills core lacks (decision 0043).
    keep_live = has_live_runs(target, j)
    run = start_run(target, j, manifest, version)
    # Records this process as the run's owner, so the stale-run sweep leaves a live run alone,
    # and closes the run as failed at exit if nothing below did (decision 0110).
    run_guard.track(target, run.id, commit=True)
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    status = "failed"  # until the load ends, so any way out closes the run
    try:
        orgs = read_orgs(source, j.id)
        names = {
            o.classification: o.name
            for o in orgs.values()
            if o.classification in ("lower", "upper", "legislature")
        }
        ensure_jurisdiction(target, j, names)
        target.commit()
        reads = iter_sessions(source, j, since)
        if session_workers <= 1 or connect_target is None:
            for read in reads:
                _check_stop()
                _write_session(target, j, read, run, keep_live, batch, counts, errors)
        else:
            _write_sessions(
                target,
                reads,
                j,
                run,
                keep_live,
                batch,
                counts,
                errors,
                session_workers,
                connect_target,
            )
        counts["events"] += 0  # always 0: a backfill writes no events (rule 5)
        status = "partial" if counts["errors"] else "succeeded"
    except BaseException as exc:  # Stopped included
        try:
            target.rollback()
        except Exception:
            pass  # the close below says whether the connection still works
        errors.append({"os_id": "", "reason": f"{type(exc).__name__}: {exc}"})
        status = "failed"
        raise
    finally:
        try:
            target.cursor().execute(
                "update ingest.runs set status = %s, finished_at = now(), counts = %s::jsonb,"
                " errors = %s::jsonb where id = %s",
                (status, json.dumps(dict(counts)), json.dumps(errors), run.id),
            )
            target.commit()
            run_guard.untrack(run.id)
        except Exception as exc:
            if status != "failed":
                raise  # a clean load whose run stays open is not done (load_state fails it)
            # keep the load's own error, not this one
            print(f"run {run.id}: could not close it: {exc}", file=sys.stderr, flush=True)
    return {"run_id": run.id, "status": status, **counts}


def _write_session(
    target: Any,
    j: Jurisdiction,
    read: Any,
    run: Run,
    keep_live: bool,
    batch: int,
    counts: Counter[str],
    errors: list[dict[str, str]],
) -> None:
    """Write one session's bills and loose votes on `target`, `batch` bills per transaction,
    adding to `counts` and `errors`."""
    failures = 0  # bills in a row that failed
    pending: list[tuple[BillSnapshot, CommitResult | None]] = []

    def tally(snap: BillSnapshot, done: CommitResult | None) -> None:
        if done is None:
            counts["kept_live"] += 1
            return
        if not done.changed:
            counts["unchanged"] += 1
        else:
            counts["inserted" if done.is_new else "updated"] += 1
        counts["events"] += done.recorded
        counts["bills"] += 1
        counts["actions"] += len(snap.actions)
        counts["votes"] += len(snap.votes)
        counts["merged_bills"] += len(snap.other_source_keys)

    def one_by_one(snaps: list[BillSnapshot]) -> None:
        """Each bill in its own transaction, with retries: the path for a batch that
        failed, so one bad bill costs only itself."""
        nonlocal failures
        for snap in snaps:
            _check_stop()

            def write(snap: BillSnapshot = snap) -> Any:
                if keep_live and written_live(target, j, snap):
                    target.commit()
                    return None
                return commit_snapshot(
                    target,
                    snap,
                    run_id=run.id,
                    run_kind="backfill",
                    raw_object_id=run.raw_object_id,
                    timezone=j.timezone,
                )

            try:
                result = with_retries(target, write)
            except Exception as exc:
                if not _usable(target):
                    raise
                failures += 1
                counts["errors"] += 1
                counts["bills_failed"] += 1
                if len(errors) < MAX_LOGGED_ERRORS:
                    errors.append(
                        {"os_id": snap.source_key, "reason": f"{type(exc).__name__}: {exc}"}
                    )
                if failures >= MAX_FAILURES_IN_A_ROW:
                    raise
                continue
            failures = 0
            tally(snap, result)

    def flush() -> None:
        """Commit the batch, then count it. A batch that fails at commit is rolled back
        and written again one bill at a time."""
        nonlocal failures
        if not pending:
            return
        _check_stop()  # a stopped load commits nothing more
        try:
            target.commit()
        except Exception:
            target.rollback()
            one_by_one([s for s, _ in pending])
        else:
            failures = 0
            for snap, done in pending:
                tally(snap, done)
        pending.clear()

    ensure_session(target, j, read.group)  # the committer finds it by identifier
    target.commit()
    for key, value in read.os_counts.items():
        counts[f"os_{key}"] += value
    for snap in read.bills:
        _check_stop()
        # Many bills share one transaction (decision 0105): over the link to the pooler
        # a begin and a commit per bill cost more than most bills' own writes.
        try:
            if keep_live and written_live(target, j, snap):
                done: CommitResult | None = None
            else:
                done = write_snapshot(
                    target,
                    snap,
                    run_id=run.id,
                    run_kind="backfill",
                    raw_object_id=run.raw_object_id,
                    timezone=j.timezone,
                )
        except Exception:
            # Nothing in the batch is committed: write it again one bill at a time,
            # where the bill that failed is retried or logged and the others go in.
            target.rollback()
            one_by_one([s for s, _ in pending] + [snap])
            pending.clear()
            continue
        pending.append((snap, done))
        if len(pending) >= batch:
            flush()
    flush()
    _check_stop()
    counts["loose_votes_written"] += write_loose_votes(
        target,
        read.loose_votes,
        jurisdiction_id=j.id,
        session_identifier=read.group.numbering.identifier,
        committees=read.loose_committees,
        run_id=run.id,
        raw_object_id=run.raw_object_id,
    )
    _check_stop()  # a stop during the loose votes rolls them back too
    target.commit()
    counts["votes"] += len(read.loose_votes)
    counts["errors"] += len(read.errors)
    for e in read.errors:
        if len(errors) < MAX_LOGGED_ERRORS:
            errors.append({"os_id": e.os_id, "reason": e.reason})


def _write_sessions(
    target: Any,
    reads: Any,
    j: Jurisdiction,
    run: Run,
    keep_live: bool,
    batch: int,
    counts: Counter[str],
    errors: list[dict[str, str]],
    workers: int,
    connect_target: Callable[[], Any],
) -> None:
    """Write up to `workers` sessions of one state at once, each on a connection of its own
    (decision 0106): `target` and up to `workers - 1` more from `connect_target`, one attempt
    each. In session mode an idle connection still holds a pooler slot, so `target` is not
    left idle, and a session that finds the pooler full takes the next connection another
    session hands back, or tries again, for up to `CONNECT_WAIT` seconds.
    Sessions hold different bills, so they rarely wait on each other's locks; a deadlock on a
    shared row (a committee) is retried like any other. Each session counts into its own
    Counter, merged here, so threads share nothing but the run."""
    free: queue.SimpleQueue[Any] = queue.SimpleQueue()
    free.put(target)
    opened: list[Any] = []
    lock = threading.Lock()
    parts: list[tuple[Counter[str], list[dict[str, str]]]] = []

    def take() -> Any:
        waited = 0.0
        while True:
            try:
                return free.get_nowait()
            except queue.Empty:
                pass
            try:
                conn = connect_target()
            except Exception as exc:
                if not pooler_full(exc) or waited >= CONNECT_WAIT:
                    raise
                try:  # a connection another session hands back beats a new one
                    return free.get(timeout=CONNECT_RETRY_EVERY)
                except queue.Empty:
                    waited += CONNECT_RETRY_EVERY
                    continue
            with lock:
                opened.append(conn)
            return conn

    def write(read: Any) -> None:
        conn = take()
        part: tuple[Counter[str], list[dict[str, str]]] = (Counter(), [])
        with lock:
            parts.append(part)
        try:
            _write_session(conn, j, read, run, keep_live, batch, *part)
        finally:
            try:
                conn.rollback()  # nothing is pending after a session; this ends a failed one
            except Exception:
                pass
            free.put(conn)

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            running: set[Future[None]] = set()
            for read in reads:  # read one session ahead of the writers, no more
                _check_stop()
                while len(running) >= workers:
                    done, running = wait(running, return_when=FIRST_COMPLETED)
                    for f in done:
                        f.result()
                running.add(pool.submit(write, read))
            for f in as_completed(running):
                f.result()
    finally:
        for c, e in parts:
            counts.update(c)
            errors.extend(e[: max(0, MAX_LOGGED_ERRORS - len(errors))])
        for conn in opened:
            conn.close()


def _usable(conn: Any) -> bool:
    """False when the connection is gone, so the state must stop."""
    try:
        conn.rollback()
        conn.cursor().execute("select 1")
        conn.rollback()
        return True
    except Exception:
        return False


def states_in_dump(source: Any) -> list[Jurisdiction]:
    cur = source.cursor()
    cur.execute("select id from os.opencivicdata_jurisdiction order by id")
    found = [BY_ID[r[0]] for r in cur.fetchall() if r[0] in BY_ID]
    return found


# Open States vote source keys are its vote event ids ('ocd-vote/<uuid>').
_UNLINKED = (
    "select distinct s.jurisdiction_id from core.vote_casts c"
    " join core.votes v on v.id = c.vote_id join core.sessions s on s.id = v.session_id"
    " where c.person_id is null and v.source_key like %s"
    " and exists (select 1 from core.person_roles r join core.chambers ch on ch.id = r.chamber_id"
    "  where ch.jurisdiction_id = s.jurisdiction_id)"
)


def unlinked_states(target: Any, states: list[Jurisdiction]) -> list[Jurisdiction]:
    """The given states that have unlinked Open States casts and legislators to link them to."""
    cur = target.cursor()
    cur.execute(_UNLINKED, ("ocd-vote/%",))
    found = {r[0] for r in cur.fetchall()}
    target.rollback()
    return [j for j in states if j.id in found]


# Open States bills core holds with no version, that only Open States writes (decision 0057).
# A bill a primary source also holds (Washington) takes its versions from that source.
_NO_VERSIONS = (
    "select b.jurisdiction_id, s.source_key from core.bills b"
    " join core.bill_source_ids s on s.bill_id = b.id and s.source = %s"
    " where b.jurisdiction_id = any(%s)"
    " and not exists (select 1 from core.bill_versions v where v.bill_id = b.id)"
    " and not exists (select 1 from core.bill_source_ids o"
    "  where o.bill_id = b.id and o.source <> s.source)"
)
# Whether the dump lists a version with a link for any of these bills.
_HAS_VERSION = (
    "select 1 from os.opencivicdata_billversion v"
    " join os.opencivicdata_billversionlink l on l.version_id = v.id and l.url <> ''"
    " where v.bill_id = any(%s) limit 1"
)
_CHUNK = 5000


def versionless_states(source: Any, target: Any, states: list[Jurisdiction]) -> list[Jurisdiction]:
    """The given states with at least one stored Open States bill that has no version while the
    dump lists one with a link for it. A state counts even when its other bills have versions
    (from a live run, say), and a bill the dump lists no linked version for never picks its
    state, so a refilled state is not picked again."""
    return _states_missing(source, target, states, _NO_VERSIONS, _HAS_VERSION)


# Open States bills core holds with no sponsor row, that only Open States writes (decision
# 0111). A bill a primary source also holds (Washington) takes its sponsors from that source.
_NO_SPONSORS = (
    "select b.jurisdiction_id, s.source_key from core.bills b"
    " join core.bill_source_ids s on s.bill_id = b.id and s.source = %s"
    " where b.jurisdiction_id = any(%s)"
    " and not exists (select 1 from core.bill_sponsors p where p.bill_id = b.id)"
    " and not exists (select 1 from core.bill_source_ids o"
    "  where o.bill_id = b.id and o.source <> s.source)"
)
# Whether the dump lists a sponsorship for any of these bills.
_HAS_SPONSOR = "select 1 from os.opencivicdata_billsponsorship where bill_id = any(%s) limit 1"


def sponsorless_states(source: Any, target: Any, states: list[Jurisdiction]) -> list[Jurisdiction]:
    """The given states with at least one stored Open States bill that has no sponsor row while
    the dump lists a sponsorship for it (decision 0111). A bill the dump lists no sponsor for
    never picks its state, so a refilled state is not picked again."""
    return _states_missing(source, target, states, _NO_SPONSORS, _HAS_SPONSOR)


# One state's Open States votes with a roll-call file URL, and the chamber their organization
# names (decision 0335).
_FILE_VOTES = (
    "select v.id, o.classification, v.dedupe_key from os.opencivicdata_voteevent v"
    " join os.opencivicdata_legislativesession s on s.id = v.legislative_session_id"
    " join os.opencivicdata_organization o on o.id = v.organization_id"
    " where s.jurisdiction_id = %s and v.dedupe_key is not null"
)
# Stored votes by source key (the unique index), whose chamber is not the file's.
_STORED_ELSEWHERE = (
    "select 1 from core.votes v join unnest(%s::text[], %s::text[]) as f(k, c)"
    " on v.source_key = f.k where v.chamber_id <> f.c limit 1"
)


def misfiled_vote_states(
    source: Any, target: Any, states: list[Jurisdiction]
) -> list[Jurisdiction]:
    """The given states with a stored Open States vote whose chamber is not the one its
    roll-call file names (decision 0335). Only votes whose file and organization disagree are
    looked up, by source key, so a state whose stored votes were moved is not picked again."""
    src, cur = source.cursor(), target.cursor()
    found = set()
    for j in states:
        if j.abbr not in vote_file_chamber_states():
            continue
        src.execute(_FILE_VOTES, (j.id,))
        wrong: dict[str, str] = {}
        for vote_id, classification, url in src.fetchall():
            chamber = vote_file_chamber(j.abbr, url)
            if chamber is not None and chamber != j.chamber_id(classification):
                wrong[vote_id] = chamber
        keys = sorted(wrong)
        for i in range(0, len(keys), _CHUNK):
            chunk = keys[i : i + _CHUNK]
            cur.execute(_STORED_ELSEWHERE, (chunk, [wrong[k] for k in chunk]))
            if cur.fetchone() is not None:
                found.add(j.id)
                break
    target.rollback()
    return [j for j in states if j.id in found]


def _states_missing(
    source: Any, target: Any, states: list[Jurisdiction], stored: str, in_dump: str
) -> list[Jurisdiction]:
    """The given states with a bill that `stored` lists (jurisdiction, Open States key) and
    `in_dump` finds a row for, checked in chunks of keys."""
    cur = target.cursor()
    cur.execute(stored, (SOURCE, [j.id for j in states]))
    keys: dict[str, list[str]] = {}
    for jurisdiction_id, key in cur.fetchall():
        keys.setdefault(jurisdiction_id, []).append(key)
    target.rollback()
    src = source.cursor()
    found = set()
    for jurisdiction_id, bill_keys in keys.items():
        for i in range(0, len(bill_keys), _CHUNK):
            src.execute(in_dump, (bill_keys[i : i + _CHUNK],))
            if src.fetchone() is not None:
                found.add(jurisdiction_id)
                break
    return [j for j in states if j.id in found]


# Bills per jurisdiction in the dump, to start the largest states first.
_SIZES = (
    "select s.jurisdiction_id, count(*) from os.opencivicdata_bill b"
    " join os.opencivicdata_legislativesession s on s.id = b.legislative_session_id"
    " group by s.jurisdiction_id"
)


def done_states(
    target: Any, states: list[Jurisdiction], manifest: DumpManifest
) -> list[Jurisdiction]:
    """The states with a succeeded backfill run from this dump (its SHA-256). `--skip-done`
    leaves them out, so a load stopped part way, or moved to another machine, does not read
    them again (decision 0086). A partial or failed run does not count."""
    cur = target.cursor()
    cur.execute(
        "select distinct r.jurisdiction_id from ingest.runs r"
        " join ingest.raw_objects o on o.run_id = r.id"
        " where r.adapter = %s and r.kind = 'backfill' and r.status = 'succeeded'"
        " and o.sha256 = decode(%s, 'hex')",
        (SOURCE, manifest.sha256),
    )
    done = {r[0] for r in cur.fetchall()}
    target.commit()
    return [j for j in states if j.id in done]


def largest_first(source: Any, states: list[Jurisdiction]) -> list[Jurisdiction]:
    cur = source.cursor()
    cur.execute(_SIZES)
    sizes = {r[0]: int(r[1]) for r in cur.fetchall()}
    return sorted(states, key=lambda j: (-sizes.get(j.id, 0), j.abbr))


def load_state(
    abbr: str,
    manifest_path: str,
    version: str,
    since: int | None,
    source_url: str,
    target_url: str,
    session_workers: int = 1,
) -> dict[str, Any]:
    """Load one state on connections of its own (one --jobs worker), with `session_workers`
    sessions at once, each on one more target connection. A failure is returned, not
    raised, so the other states go on. That includes a failed connect: raised from a --jobs
    worker, it would skip the retry pass and end the whole command once the others finish."""
    _stop_on_term()  # in a --jobs worker process; k03.sh stop signals the whole group
    if _stop.is_set():
        return {"state": abbr, "status": "stopped"}
    opened: list[Any] = []
    try:
        source = connect_waiting(source_url)
        opened.append(source)
        target = connect_waiting(target_url)
        opened.append(target)
        source.autocommit = True  # read only; no long transaction on the staging copy
        manifest = DumpManifest.load(Path(manifest_path))
        result = backfill_state(
            source,
            target,
            JURISDICTIONS[abbr],
            manifest,
            version,
            since,
            session_workers=session_workers,
            connect_target=lambda: connect(target_url),
        )
        return {"state": abbr, **result}
    except Stopped:
        return {"state": abbr, "status": "stopped"}
    except Exception as exc:
        return {"state": abbr, "status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        for conn in opened:
            conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--state", action="append", help="two-letter code; repeat for more")
    parser.add_argument("--since", type=int, help="skip sessions that end before this year")
    parser.add_argument(
        "--unlinked", action="store_true", help="only states with casts to link to legislators"
    )
    parser.add_argument(
        "--missing-versions",
        action="store_true",
        help="only states whose Open States bills have no versions yet",
    )
    parser.add_argument(
        "--missing-sponsors",
        action="store_true",
        help="only states whose Open States bills have no sponsors yet",
    )
    parser.add_argument(
        "--misfiled-votes",
        action="store_true",
        help="only states with stored votes in a chamber their roll-call file does not name",
    )
    parser.add_argument("--jobs", type=int, default=1, help="states to load at once")
    parser.add_argument(
        "--session-workers",
        type=int,
        default=1,
        help="sessions of one state to write at once, each on a connection of its own",
    )
    parser.add_argument(
        "--skip-done",
        action="store_true",
        help="leave out states with a succeeded backfill run from this dump",
    )
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.session_workers < 1:
        parser.error("--session-workers must be at least 1")
    source_url = os.environ.get("OS_DATABASE_URL") or os.environ.get("STAGING_DATABASE_URL")
    target_url = os.environ.get("DATABASE_URL")
    if not source_url or not target_url:
        print("set OS_DATABASE_URL (or STAGING_DATABASE_URL) and DATABASE_URL", file=sys.stderr)
        return 2
    manifest = DumpManifest.load(args.manifest)  # fail early on a bad manifest
    source, target = connect_waiting(source_url), connect_waiting(target_url)
    source.autocommit = True  # read only; no long transaction on the staging copy
    try:
        states = (
            [JURISDICTIONS[s.lower()] for s in args.state] if args.state else states_in_dump(source)
        )
        if args.unlinked or args.missing_versions or args.missing_sponsors or args.misfiled_votes:
            picked: set[str] = set()
            if args.unlinked:
                unlinked = unlinked_states(target, states)
                print(json.dumps({"unlinked": [j.abbr for j in unlinked]}), flush=True)
                picked |= {j.id for j in unlinked}
            if args.missing_versions:
                versionless = versionless_states(source, target, states)
                print(json.dumps({"missing_versions": [j.abbr for j in versionless]}), flush=True)
                picked |= {j.id for j in versionless}
            if args.missing_sponsors:
                sponsorless = sponsorless_states(source, target, states)
                print(json.dumps({"missing_sponsors": [j.abbr for j in sponsorless]}), flush=True)
                picked |= {j.id for j in sponsorless}
            if args.misfiled_votes:
                misfiled = misfiled_vote_states(source, target, states)
                print(json.dumps({"misfiled_votes": [j.abbr for j in misfiled]}), flush=True)
                picked |= {j.id for j in misfiled}
            states = [j for j in states if j.id in picked]
        if args.skip_done:
            done = done_states(target, states, manifest)
            print(json.dumps({"skipped_done": [j.abbr for j in done]}), flush=True)
            states = [j for j in states if j not in done]
        states = largest_first(source, states)
    finally:
        source.close()
        target.close()
    version = code_version()
    work = [
        (
            j.abbr,
            str(args.manifest),
            version,
            args.since,
            source_url,
            target_url,
            args.session_workers,
        )
        for j in states
    ]
    # A state whose run failed, or skipped a bill, runs once more: the bills it skipped are still
    # missing or old, so the second run writes them. Anything still incomplete exits 1, so the
    # K-03 job does not mark the month done.
    _stop_on_term()
    incomplete = _load_all(work, args.jobs)
    if _stop.is_set():
        print(json.dumps({"stopped": True}), flush=True)
        return 1
    if incomplete:
        again = set(incomplete)
        incomplete = _load_all([w for w in work if w[0] in again], args.jobs)
    if incomplete:
        print(json.dumps({"incomplete": incomplete}), flush=True)
        return 1
    return 0


def _load_all(work: list[tuple[Any, ...]], jobs: int) -> list[str]:
    """Load each state, `jobs` at a time. Returns the states that failed or skipped a bill."""
    incomplete: list[str] = []

    def report(result: dict[str, Any]) -> None:
        print(json.dumps(result, sort_keys=True), flush=True)
        if result.get("status") == "failed" or result.get("bills_failed"):
            incomplete.append(result["state"])

    if jobs == 1:
        for w in work:
            report(load_state(*w))
    else:
        with ProcessPoolExecutor(max_workers=min(jobs, len(work) or 1)) as pool:
            for future in as_completed([pool.submit(load_state, *w) for w in work]):
                report(future.result())
    return sorted(incomplete)


if __name__ == "__main__":
    sys.exit(main())
