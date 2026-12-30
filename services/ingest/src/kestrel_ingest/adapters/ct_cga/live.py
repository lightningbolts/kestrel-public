"""The Connecticut fast adapter's live runner (K-146, decision 0259).

    python -m kestrel_ingest.adapters.ct_cga.live
    python -m kestrel_ingest.adapters.ct_cga.live --fill-casts [--dry-run]

`--fill-casts` (K-356, decision 0427) reads again the stored PDF of every roll call stored
without casts and adds the casts that now add up, as a backfill run with no request to the CGA
(`fill`).

The CGA rewrites its `/pub/data/` CSVs on the hour, so cron starts this runner at 5 and 15
minutes past each hour (the second start catches a late rewrite and costs a few MDTMs when there
is none). One anonymous FTP login per run (`FtpClient.open`), paced at one command a second:

1. **The bill files.** An MDTM of each `/pub/data/` file the parser reads; a file whose time
   moved is fetched, and then the newest session's two bill text folders (`/<year>/tob/{h,s}/pdf/`)
   and its fiscal note folder (`/<year>/fn/pdf/`, K-478) are listed. The CGA rewrites every
   file each hour even when nothing changed, so when every moved file and the three listings
   match the last stored copies, nothing more is read or stored
   (rule 4, K-265). Otherwise the files whose time did not move are read once for the parse, and
   whatever changed is stored raw before it is parsed (rule 3).
2. **The bills.** Every bill is parsed from the files, whole. A bill whose snapshot hash matches
   the cursor's is skipped; each other one is committed in its own transaction. A bill whose
   commit fails is logged and retried next run.
3. **The roll calls.** The newest session's House and Senate vote folders are listed. Each new
   PDF joins a queue; each run reads up to `VOTES_PER_RUN` of them, stores each raw, checks its
   casts against its printed counts, and writes it with `commit_bill_votes`. A roll call on a
   bill core does not hold yet waits for a later run, up to `MAX_ATTEMPTS`. A roll call already
   stored is never fetched again from the listing.
4. **Roll calls whose counts failed** (K-265, decision 0344). Up to `RECHECK_PER_RUN` of them
   a run, each at most once per `RECHECK_AFTER`: an MDTM, and the PDF only when its time moved.
   A corrected PDF is stored and written again; once its casts add up it leaves the rotation.

A run with nothing new sends five MDTMs and lists the two vote folders: seven FTP commands
(`requests` counts each MDTM and RETR).

The first run (no cursor) is a backfill: no events, no deliveries (rule 5). The roll calls it
lists are history too: a roll call taken before the backfill day writes no event wherever it is
first stored. While the queue is not empty the runner keeps running at every start, even out of
session (decision 0149, section 1).

A `bill_history.csv` that shrinks by more than `SHRINK_ROWS` rows within one session year is
taken for a file caught mid-write: nothing is committed and the next start reads it again, so a
half-written file never removes actions.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from kestrel_ingest.adapters.ct_cga import fill, hearings
from kestrel_ingest.adapters.ct_cga.parse import (
    CT,
    DATA_FILES,
    FN_LISTING,
    HOST,
    LISTINGS,
    SOURCE,
    TZ,
    VOTES_SOURCE,
    VoteFile,
    data_url,
    listing_url,
    parse_roll_call,
    pdf_text,
    read_files,
    session_years,
    snapshots,
    vote_file,
    vote_snap,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.http import FtpClient, FtpSession, Response, live_user_agent
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.ct_cga.live"
VOTES_PER_RUN = 120  # about 6 minutes of PDFs at one command a second
MAX_ATTEMPTS = 48  # a roll call whose bill never appears is dropped after two days of tries
SHRINK_ROWS = 5  # the CGA may delete a mistaken row; more than this is a file mid-write
SAVE_EVERY = 25  # roll calls between cursor saves, so a stopped run resumes
RECHECK_PER_RUN = 6  # roll calls whose counts failed, re-checked per run (K-265)
RECHECK_AFTER = timedelta(days=1)  # each one at most once a day


class IncompleteFile(Exception):
    pass


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def snap_hash(snap: BillSnapshot) -> str:
    return hashlib.sha256(snap.model_dump_json().encode()).hexdigest()[:20]


def _listing_body(names: list[str]) -> bytes:
    return "".join(f"{n}\n" for n in sorted(names)).encode()


class Ftp:
    """The run's one FTP login, opened on first use and counted per command."""

    def __init__(self, client: Any, ctx: RunContext) -> None:
        self.client = client
        self.ctx = ctx
        self._session: FtpSession | None = None

    def session(self) -> FtpSession:
        if self._session is None:
            self._session = self.client.open(HOST)
        return self._session

    def get(self, url: str, *, last_modified: str | None = None, mdtm: bool = True) -> Response:
        """Counted per FTP command (K-265): the MDTM, and the RETR unless the MDTM answered
        304."""
        resp = self.session().get(url, last_modified=last_modified, mdtm=mdtm)
        self.ctx.client.requests += int(mdtm) + int(resp.status != 304)
        return resp

    def list(self, url: str) -> list[str]:
        self.ctx.client.requests += 1
        return self.session().list(url)

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None


def ensure_session(conn: Any, identifier: str) -> None:
    """The session a bill names, when Open States has not loaded it yet (a new year's first
    bills). Open States fills its dates; `on conflict do nothing` leaves its row alone."""
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true) on conflict do nothing",
        (CT, identifier, f"{identifier} Regular Session"),
    )
    conn.commit()


def _history_rows(body: bytes) -> dict[str, int]:
    """Rows per session year, counted without parsing every field."""
    out: dict[str, int] = {}
    for line in body.decode("utf-8-sig", "replace").splitlines()[1:]:
        year = line[1:5]
        if year.isdigit():
            out[year] = out.get(year, 0) + 1
    return out


class Runner:
    def __init__(self, ctx: RunContext, ftp: Ftp, cursor: dict[str, Any], kind: RunKind) -> None:
        self.ctx = ctx
        self.ftp = ftp
        self.kind = kind
        self.stamps: dict[str, str] = dict(cursor.get("stamps") or {})
        self.shas: dict[str, str] = dict(cursor.get("shas") or {})
        self.rows: dict[str, int] = dict(cursor.get("rows") or {})
        self.bills: dict[str, str] = dict(cursor.get("bills") or {})
        self.year: int | None = cursor.get("year")
        self.since: str = cursor.get("since") or ctx.today.isoformat()
        self.votes_done: dict[str, list[str]] = {
            k: list(v) for k, v in (cursor.get("votes_done") or {}).items()
        }
        self.queue: dict[str, int] = dict(cursor.get("vote_queue") or {})  # path -> attempts
        # path -> {"stamp": MDTM, "sha": the stored PDF's SHA-256, "at": last check}
        self.recheck: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (cursor.get("vote_recheck") or {}).items()
        }
        self.recheck_seeded = not cursor or "vote_recheck" in cursor

    def value(self) -> dict[str, Any]:
        return {
            "stamps": self.stamps,
            "shas": self.shas,
            "rows": self.rows,
            "bills": self.bills,
            "year": self.year,
            "since": self.since,
            "votes_done": self.votes_done,
            "vote_queue": self.queue,
            "vote_recheck": self.recheck,
            "checked_at": self.ctx.now.isoformat(),
        }

    def save(self) -> None:
        save_cursor(self.ctx.conn, SOURCE, CT, Cursor(self.value()))

    # --- the bill files ---------------------------------------------------------------------

    def fetch_moved(self) -> tuple[dict[str, bytes], dict[str, str]]:
        """The `/pub/data/` files whose MDTM time moved, and their new times."""
        bodies: dict[str, bytes] = {}
        stamps: dict[str, str] = {}
        for name in DATA_FILES:
            resp = self.ftp.get(data_url(name), last_modified=self.stamps.get(name))
            if resp.status == 304:
                continue
            if resp.status != 200:
                raise fast.FetchFailed(f"{data_url(name)}: FTP {resp.status}")
            bodies[name] = resp.body
            if resp.last_modified:
                stamps[name] = resp.last_modified
        return bodies, stamps

    def read_rest(self, moved: dict[str, bytes]) -> dict[str, bytes]:
        """Every file the parser reads: a file whose time did not move is read once for the
        parse, only when another file's bytes changed (K-265)."""
        bodies = dict(moved)
        for name in DATA_FILES:
            if name not in bodies:
                resp = self.ftp.get(data_url(name), mdtm=False)
                if resp.status != 200:
                    raise fast.FetchFailed(f"{data_url(name)}: FTP {resp.status}")
                bodies[name] = resp.body
        return bodies

    def store_new(self, label: str, bodies: dict[str, bytes], url: Any) -> dict[str, int]:
        """Store raw (rule 3) each body whose bytes differ from the last stored copy."""
        parts = tuple(
            RawPart(
                name,
                url(name),
                datetime.now(UTC),
                200,
                "text/plain" if name in LISTINGS else "text/csv",
                body,
            )
            for name, body in bodies.items()
            if self.shas.get(name) != _sha(body)
        )
        if not parts:
            return {}
        self.ctx.counts["files_changed"] += len(parts)
        return self.ctx.sink(
            RawObject(RawRef(SOURCE, f"{label}/{self.ctx.now:%Y%m%dT%H%M}"), parts)
        )

    def bills_pass(self) -> None:
        moved, stamps = self.fetch_moved()
        if not moved and self.year is not None:
            self.ctx.counts["unchanged_files"] += 1
            return
        history = moved.get("bill_history.csv")
        known = [int(y) for y in _history_rows(history)] if history is not None else []
        year = max(known + [self.year or 0]) or self.ctx.today.year
        listings = {
            kind: _listing_body(self.ftp.list(listing_url(year, kind)))
            for kind in LISTINGS
            if kind.startswith("tob-") or kind == FN_LISTING  # the fiscal notes: K-478
        }
        if self.year is not None and all(
            self.shas.get(name) == _sha(body) for name, body in {**moved, **listings}.items()
        ):  # rewritten on the hour with the same bytes: nothing read further or stored (rule 4)
            self.stamps.update(stamps)
            self.year = year
            self.ctx.counts["unchanged_files"] += 1
            return
        bodies = self.read_rest(moved)
        ids = self.store_new("data", bodies, data_url)
        ids.update(self.store_new("listing", listings, lambda kind: listing_url(year, kind)))
        self.year = year
        rows = _history_rows(bodies["bill_history.csv"])
        for y, n in rows.items():
            before = self.rows.get(y)
            if before is not None and n < before - SHRINK_ROWS:
                raise IncompleteFile(
                    f"bill_history.csv has {n} rows for {y}, {before} last time:"
                    " taken for a file mid-write, read again next run"
                )
        raw_id = ids.get("bill_history.csv") or next(iter(ids.values()))
        text_paths = [
            line
            for kind, body in listings.items()
            if kind != FN_LISTING
            for line in body.decode().split()
        ]
        files = read_files(bodies, text_paths, listings[FN_LISTING].decode().split())
        for session_year in session_years(files):
            ensure_session(self.ctx.conn, session_year)
        failed = False
        for snap in snapshots(files):
            h = snap_hash(snap)
            if self.bills.get(snap.source_key) == h:
                self.ctx.counts["unchanged"] += 1
                continue
            try:
                done = commit_snapshot(
                    self.ctx.conn,
                    snap,
                    run_id=self.ctx.run_id,
                    run_kind=self.kind,
                    raw_object_id=raw_id,
                    timezone=TZ,
                )
            except Exception as e:  # one bad bill must not stop the run
                self.ctx.conn.rollback()
                self.ctx.errors.append(
                    {"ref": snap.source_key, "error": f"{type(e).__name__}: {e}"}
                )
                failed = True
                continue
            self.bills[snap.source_key] = h
            self.ctx.counts["changed" if done.changed else "unchanged"] += 1
            self.ctx.counts["events"] += done.recorded
        if failed:  # read the files again next run; committed bills are skipped by hash
            return
        self.stamps.update(stamps)
        self.rows = rows
        for name, body in {**bodies, **listings}.items():
            self.shas[name] = _sha(body)

    # --- the roll calls ---------------------------------------------------------------------

    def list_votes(self) -> None:
        if self.year is None:
            return
        done = set(self.votes_done.get(str(self.year), ()))
        for kind in LISTINGS:
            if not kind.startswith("vote-"):
                continue
            for path in self.ftp.list(listing_url(self.year, kind)):
                if path not in done and path not in self.queue and vote_file(path) is not None:
                    self.queue[path] = 0
                    self.ctx.counts["votes_listed"] += 1

    def votes_pass(self) -> None:
        self.list_votes()
        for i, path in enumerate(sorted(self.queue)[:VOTES_PER_RUN], start=1):
            vf = vote_file(path)
            assert vf is not None
            self.one_vote(vf)
            if i % SAVE_EVERY == 0:
                self.save()

    def one_vote(self, vf: VoteFile) -> None:
        try:
            resp = self.ftp.get(vf.url, mdtm=False)
            if resp.status == 404:  # renamed or withdrawn since the listing
                self.queue.pop(vf.path, None)
                return
            if resp.status != 200:
                raise fast.FetchFailed(f"{vf.url}: FTP {resp.status}")
            result = self.commit_vote(vf, resp)
        except Exception as e:
            self.ctx.conn.rollback()
            self.retry(vf, f"{type(e).__name__}: {e}")
            return
        if result is None:  # the bill is not in core yet
            self.retry(vf, "no such bill yet", quiet=True)
            return
        self.queue.pop(vf.path, None)
        self.votes_done.setdefault(str(vf.year), []).append(vf.path)
        self.ctx.counts["votes"] += 1
        self.ctx.counts["events"] += result.recorded

    def commit_vote(self, vf: VoteFile, resp: Response) -> Any:
        """Store the PDF raw (rule 3), parse it, and write it; None when its bill is not in core
        yet. A roll call whose casts do not add up joins the recheck rotation."""
        ids = self.ctx.sink(
            RawObject(RawRef(VOTES_SOURCE, f"vote/{vf.name}"), (fast.part_of("vote", resp),))
        )
        snap = vote_snap(vf, parse_roll_call(pdf_text(resp.body), vf))
        history = self.kind == "backfill" or snap.voted_on < date.fromisoformat(self.since)
        result = commit_bill_votes(
            self.ctx.conn,
            [snap],
            source=VOTES_SOURCE,
            jurisdiction_id=CT,
            session_identifier=str(vf.year),
            bill_type=vf.bill.bill_type,
            base_number=vf.bill.base_number,
            run_id=self.ctx.run_id,
            run_kind="backfill" if history else "live",
            raw_object_id=ids["vote"],
        )
        if result is None:
            return None
        if snap.count_failed:
            self.ctx.counts["count_failed"] += 1
            self.recheck[vf.path] = {
                "stamp": resp.last_modified,
                "sha": _sha(resp.body),
                "at": self.ctx.now.isoformat(),
            }
        else:
            self.recheck.pop(vf.path, None)
        return result

    # --- roll calls whose counts failed, on a slower rotation (K-265) ------------------------

    def seed_recheck(self) -> None:
        """A cursor from before K-265 holds no rotation: the stored roll calls whose casts did
        not add up are read from core once, with their stored payload's SHA-256."""
        cur = self.ctx.conn.cursor()
        cur.execute(
            "select r.url, r.sha256 from core.votes v"
            " join ingest.raw_objects r on r.id = v.raw_object_id"
            " where r.source = %s and v.counts_match is false and v.removed_at is null",
            (VOTES_SOURCE,),
        )
        for url, sha in cur.fetchall():
            path = urlsplit(url).path
            if vote_file(path) is not None:
                self.recheck[path] = {"stamp": None, "sha": bytes(sha).hex(), "at": None}
        self.ctx.conn.commit()

    def recheck_pass(self) -> None:
        """Up to `RECHECK_PER_RUN` roll calls whose counts failed, each at most once per
        `RECHECK_AFTER`, oldest check first. An MDTM that has not moved costs one command; a
        PDF with the same bytes is not stored again (rule 4); a corrected PDF is stored, parsed
        and written, and leaves the rotation once its casts add up."""
        if not self.recheck_seeded:
            self.seed_recheck()
            self.recheck_seeded = True
        cutoff = self.ctx.now - RECHECK_AFTER
        due = sorted(
            (
                (entry.get("at") or "", path)
                for path, entry in self.recheck.items()
                if entry.get("at") is None or datetime.fromisoformat(entry["at"]) <= cutoff
            ),
        )[:RECHECK_PER_RUN]
        for _, path in due:
            vf = vote_file(path)
            entry = self.recheck[path]
            if vf is None:
                self.recheck.pop(path, None)
                continue
            try:
                resp = self.ftp.get(vf.url, last_modified=entry.get("stamp"))
                if resp.status == 404:  # withdrawn: the stored roll call stays as it was
                    self.recheck.pop(path, None)
                    continue
                if resp.status not in (200, 304):
                    raise fast.FetchFailed(f"{vf.url}: FTP {resp.status}")
                self.ctx.counts["votes_rechecked"] += 1
                if resp.status == 304 or _sha(resp.body) == entry.get("sha"):
                    entry["stamp"] = resp.last_modified or entry.get("stamp")
                    entry["at"] = self.ctx.now.isoformat()
                    continue
                result = self.commit_vote(vf, resp)
            except Exception as e:
                self.ctx.conn.rollback()
                entry["at"] = self.ctx.now.isoformat()
                self.ctx.errors.append({"ref": vf.name, "error": f"{type(e).__name__}: {e}"})
                continue
            if result is None:  # the bill left core; try again at the next turn
                entry["at"] = self.ctx.now.isoformat()
                continue
            self.ctx.counts["votes_reread"] += 1
            self.ctx.counts["events"] += result.recorded

    def retry(self, vf: VoteFile, error: str, quiet: bool = False) -> None:
        attempts = self.queue.get(vf.path, 0) + 1
        if attempts >= MAX_ATTEMPTS:
            self.queue.pop(vf.path, None)
            self.ctx.errors.append({"ref": vf.name, "error": f"dropped after {attempts}: {error}"})
            return
        self.queue[vf.path] = attempts
        if quiet:
            self.ctx.counts["votes_waiting"] += 1
        else:
            self.ctx.errors.append({"ref": vf.name, "error": error})


class VotesProbe:
    """The cheap check of poll mode (K-762, decision 0726): a listing of the two vote folders,
    through the same anonymous FTP access the run uses. `SourceProbe` is HTTP-only, so this small
    class lists each folder and compares the LIST lines (each file's time, size and name). An
    unchanged folder costs one command; the first sight of a folder is its baseline. The run
    tells the probe the session year whose folders it reads (`note`)."""

    def __init__(self, ftp: Any = None) -> None:
        self._ftp = ftp
        self.year: int | None = None
        self.lines: dict[str, tuple[str, ...]] = {}

    def note(self, year: int | None) -> None:
        if year != self.year:
            self.lines = {}
        self.year = year

    def __call__(self, client: Any) -> bool:
        if self.year is None:
            return False
        ftp = self._ftp
        if ftp is None:
            agent = getattr(client, "user_agent", None) or live_user_agent()
            ftp = FtpClient(agent)
            self._ftp = ftp
        session = ftp.open(HOST)
        try:
            changed = False
            for kind in ("vote-h", "vote-s"):
                url = listing_url(self.year, kind)
                current = tuple(sorted(session.dir_lines(url)))
                before = self.lines.get(url)
                self.lines[url] = current
                if before is not None and before != current:
                    changed = True
            return changed
        finally:
            session.close()


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[int | None], None] | None = None,
) -> RunResult | None:
    """One cron start. `client` is an `FtpClient` (or the test kit's stand-in)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    ensure_state(conn, "ct")
    conn.commit()
    cursor = load_cursor(conn, SOURCE, CT).value
    session = fast.in_session(conn, CT, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=bool(cursor.get("vote_queue")),
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("ct-cga"),
    ):
        return None
    kind: RunKind = "live" if cursor else "backfill"

    def work(ctx: RunContext) -> None:
        ftp = Ftp(client, ctx)
        runner = Runner(ctx, ftp, cursor, kind)
        try:
            try:
                runner.bills_pass()
            except IncompleteFile as e:
                ctx.errors.append({"ref": "bill_history.csv", "error": str(e)})
            runner.votes_pass()
            runner.recheck_pass()
        finally:
            ftp.close()
        runner.save()
        if note is not None:
            note(runner.year)

    return fast.run_cycle(
        conn,
        fast.CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=CT,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def fill_main(argv: list[str]) -> int:
    """`--fill-casts [--dry-run]`: fill the stored roll calls without casts (`fill`)."""
    if argv not in ([], ["--dry-run"]):
        print(f"usage: python -m {MODULE} [--fill-casts [--dry-run]]", file=sys.stderr)
        return 2
    dry_run = argv == ["--dry-run"]
    conn = connect(fast.normalizer_url())
    try:
        result = fill.run_fill(conn, fast.raw_store(), dry_run=dry_run)
    finally:
        conn.close()
    label = "dry run" if dry_run else f"run {result.run_id}"
    print(f"{label} {SOURCE} --fill-casts: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


def run_all(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    note: Callable[[int | None], None] | None = None,
) -> RunResult | None:
    """The FTP bill run, then the bulletin's meetings over HTTP (K-513)."""
    first = not bool(load_cursor(conn, SOURCE, CT).value)
    result = run_live(conn, FtpClient(client.user_agent), store, note=note)
    if result is not None:
        try:
            hearings.run_live(conn, client, store, live=not first)
        except Exception as e:  # noqa: BLE001 - the bill run is already committed
            print(f"{SOURCE}-hearings: {type(e).__name__}: {e}", file=sys.stderr)
    return result


def main(argv: list[str]) -> int:
    if argv[:1] == ["--fill-casts"]:
        return fill_main(argv[1:])
    probe = VotesProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: run_all(conn, client, store, note=probe.note),
        probe=probe,
        jurisdiction_id=CT,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
