"""The New Hampshire live runner (K-138, decision 0189).

    python -m kestrel_ingest.adapters.nh_gencourt.live
    python -m kestrel_ingest.adapters.nh_gencourt.live --fill-casts [--dry-run]

`--fill-casts` (K-356, decision 0427) parses the stored dump again and commits, as a backfill
run with no request to the General Court, each bill with a roll call stored without casts whose
snapshot changed (`fill`).

Cron starts it every 3 minutes under `flock -n`. In session it polls at every start; out of
session, once a day (decision 0149, section 1). One poll, at the host's `Crawl-delay: 11`:

1. The dump's index page. Loading it is what regenerates the files: their Last-Modified moves
   to that second. The page is a trigger, not data, and is not stored (decision 0189).
2. `Docket.txt` and `RollCallSummary.txt`, each with a conditional GET. The regeneration gives
   every file a new ETag even when its bytes are the same, so a file is new only when its
   SHA-256 differs from the last one stored.
3. Only when the Docket changed: `LSRs.txt`, `LsrSponsors.txt` and `legislators.txt` (titles,
   sponsors, member names). Only when the summary changed: `RollCallHistory.txt` (positions).

The files that changed go to R2 and `ingest.raw_objects` first (rule 3). A file that did not
change is read back from R2 by the key in the cursor. A poll that finds no change stores
nothing and writes only the run log (rule 4).

Every bill of the current year is parsed, and only the bills whose snapshot differs from the
last committed one (a digest per bill in the cursor) go to the committer. A bill that fails is
logged, keeps its old digest, and is tried again next poll.

The first run (no cursor) is a backfill: no events and no deliveries (rule 5). It saves its
progress every 200 bills and stays a backfill until every bill is in, so a stopped first run
resumes silently.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.nh_gencourt.parse import (
    FILES,
    INDEX_URL,
    NH,
    SOURCE,
    TZ,
    Dump,
    parse_dump,
    url,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.numbering import ensure_term
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

MODULE = "kestrel_ingest.adapters.nh_gencourt.live"
POLLED = ("docket", "summary")  # every poll
WITH_DOCKET = ("lsrs", "sponsors", "members")  # when the Docket changed
WITH_SUMMARY = ("history", "members")  # when the roll call summary changed
SAVE_EVERY = 200


def digest(snap: BillSnapshot) -> str:
    return content_hash(normalize(snap)).hex()[:32]


def ensure_session(conn: Any, identifier: str) -> None:
    """New Hampshire's jurisdiction and chambers, and the year's core.sessions row, when Open
    States has not made them yet. The session's dates are left for the Open States runner to
    fill (decision 0107); without them the runner polls once a day."""
    ensure_state(conn, "nh")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (NH, identifier, f"{identifier} Regular Session"),
    )
    # The two-year term that numbers the year's bills, with the year as its child (decision
    # 0389).
    ensure_term(conn.cursor(), NH, "nh", int(identifier))
    conn.commit()


def read_back(store: RawStore, held: dict[str, Any]) -> bytes | None:
    get = getattr(store, "get", None)
    if get is None or not held.get("key"):
        return None
    try:
        body = bytes(get(held["key"]))
    except Exception:  # missing or unreadable: fetch the file again
        return None
    return body if hashlib.sha256(body).hexdigest() == held.get("sha") else None


class _Poll:
    """One poll's files: fetched when changed, else read back from the raw store."""

    def __init__(self, ctx: RunContext, cursor: dict[str, Any]) -> None:
        self.ctx = ctx
        self.files: dict[str, dict[str, Any]] = dict(cursor.get("files") or {})
        self.validators: dict[str, dict[str, str]] = dict(cursor.get("validators") or {})
        self.fresh: dict[str, RawPart] = {}
        self.bodies: dict[str, bytes] = {}

    def fetch(self, name: str) -> bool:
        """A conditional GET of one file. True when its bytes are new."""
        if name in self.bodies:
            return name in self.fresh
        part = fast.fetch_if_changed(self.ctx.client, name, url(name), self.validators)
        if part is None:  # 304: the same file as the last 200
            body = read_back(self.ctx.store, self.files.get(name, {}))
            if body is not None:
                self.bodies[name] = body
                return False
            self.validators.pop(url(name), None)  # nothing to read back: fetch it in full
            part = fast.fetch_if_changed(self.ctx.client, name, url(name), self.validators)
            if part is None:
                raise FetchFailed(f"{url(name)}: 304 to an unconditional GET")
        self.bodies[name] = part.body
        if hashlib.sha256(part.body).hexdigest() == self.files.get(name, {}).get("sha"):
            return False
        self.fresh[name] = part
        return True

    def load(self, name: str) -> None:
        """A file this poll did not need to fetch: read back, else fetched."""
        if name in self.bodies:
            return
        body = read_back(self.ctx.store, self.files.get(name, {}))
        if body is not None:
            self.bodies[name] = body
        else:
            self.fetch(name)

    def store(self, now: datetime) -> None:
        """Rule 3: every changed file to R2 and ingest.raw_objects, before it is parsed."""
        if not self.fresh:
            return
        parts = tuple(self.fresh.values())
        ids = self.ctx.sink(RawObject(RawRef(SOURCE, f"dump/{now:%Y%m%dT%H%M%SZ}"), parts))
        for part in parts:
            self.files[part.name] = {
                "sha": part.sha256.hex(),
                "key": object_key(SOURCE, part.sha256),
                "raw_id": ids[part.name],
            }
        self.ctx.counts["files_changed"] += len(parts)


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, NH).value
    backfill_open = bool(cursor.get("backfill_open"))
    session = fast.in_session(conn, NH, today)
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=backfill_open,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("nh-gencourt"),
    )
    if not due:
        return None
    kind: RunKind = "backfill" if not cursor or backfill_open else "live"

    def work(ctx: RunContext) -> None:
        poll = _Poll(ctx, cursor)
        index = ctx.client.get(INDEX_URL)
        if index.status != 200:
            raise FetchFailed(f"{INDEX_URL}: HTTP {index.status}")
        first = not poll.files
        docket = poll.fetch("docket")
        summary = poll.fetch("summary")
        digests: dict[str, str] = dict(cursor.get("bills") or {})

        def save(open_: bool) -> None:
            save_cursor(
                ctx.conn,
                SOURCE,
                NH,
                Cursor(
                    {
                        "files": poll.files,
                        "validators": poll.validators,
                        "bills": digests,
                        "backfill_open": open_,
                        "checked_at": now.isoformat(),
                    }
                ),
            )

        if not (docket or summary or first or backfill_open):
            ctx.counts["unchanged"] += 1
            save(False)
            return
        for name in (
            *(WITH_DOCKET if docket or first else ()),
            *(WITH_SUMMARY if summary or first else ()),
        ):
            poll.fetch(name)
        for name in FILES:
            poll.load(name)
        poll.store(now)
        skipped: list[str] = []
        snaps = parse_dump(Dump(poll.bodies), skipped)
        ctx.counts["skipped"] += len(skipped)
        if snaps:
            # The dump's year, which the source key leads with ("2026/HB561"); the snapshot's
            # session is the two-year term for most types (decision 0389).
            ensure_session(ctx.conn, snaps[0].source_key.split("/", 1)[0])
        raw_id = poll.files["docket"]["raw_id"]
        done = 0
        for snap in snaps:
            d = digest(snap)
            if digests.get(snap.source_key) == d:
                continue
            try:
                result = commit_snapshot(
                    ctx.conn,
                    snap,
                    run_id=ctx.run_id,
                    run_kind=kind,
                    raw_object_id=raw_id,
                    timezone=TZ,
                )
            except Exception as e:  # one bad bill must not stop the run
                ctx.conn.rollback()
                ctx.errors.append({"ref": snap.source_key, "error": f"{type(e).__name__}: {e}"})
                continue
            digests[snap.source_key] = d
            ctx.counts["changed" if result.changed else "unchanged"] += 1
            ctx.counts["events"] += result.recorded
            done += 1
            if kind == "backfill" and done % SAVE_EVERY == 0:
                save(True)  # a stopped first run resumes here, still silent
        save(kind == "backfill" and bool(ctx.errors))

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=NH,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def fill_main(argv: list[str]) -> int:
    """`--fill-casts [--dry-run]`: commit again the bills with roll calls stored without casts
    (`fill`, which imports this module)."""
    from kestrel_ingest.adapters.nh_gencourt import fill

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


def _run_live(conn: Any, client: Fetcher, store: RawStore) -> RunResult | None:
    """The bill poll, then the committee calendar as its own budgeted run (K-548)."""
    from kestrel_ingest.adapters.nh_gencourt import hearings

    result = run_live(conn, client, store)
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


def main(argv: list[str]) -> int:
    if argv[:1] == ["--fill-casts"]:
        return fill_main(argv[1:])
    return fast.main(argv, source=SOURCE, module=MODULE, run=_run_live)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
