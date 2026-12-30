"""The bill text search index (K-385, decision 0448): `core.bill_text_search`.

    python -m kestrel_ingest.text.search_index --backfill [--jurisdiction wa] [--limit N]
        [--dry-run] [--pause S]
    python -m kestrel_ingest.text.search_index --jobs [--limit N]

Each live version with text gets one row per chunk of its text: a `tsvector` (English, with
positions, so a quoted phrase matches) and no text. The text is read from object storage (the
`text_object_key` the fetch job stored, through the text worker's store) and parsed by Postgres's
`to_tsvector` in the insert, so no text is written to the database. A chunk is at most
CHUNK_WORDS words and repeats the last OVERLAP_WORDS words of the chunk before it, which keeps
every position under Postgres's limit of 16,383 and a phrase across the cut findable. A text
past MAX_CHUNKS chunks is indexed up to there.

Each row carries the bill, its session and stage, the version's date and ordinal, and
`latest`: whether the version is the bill's newest with text, in the order the bill page uses
(`apps/web/lib/data/versions.ts` `orderVersions`, decision 0392), so a search can keep to each
bill's latest version.

The work is per bill (`index_bills`): it reads the bill's live versions and its index rows,
reads from object storage only the texts whose hash or chunker differs from the indexed one,
and writes only what changed. A second run over the same texts writes nothing. Nothing here
writes an event or a delivery (rule 5): the index is not part of a bill's snapshot.

Two ways in:

* **Jobs** (`--jobs`): a trigger on `core.bill_versions` (the migration `k385_bill_text_search`)
  drops a version's rows the moment it is removed or its text changes, and queues an
  `index_text` job for the bill; this runs those jobs. A trigger on `core.bills` keeps the copied
  stage and session current and drops a removed bill's rows. Its cron line waits for the owner.
* **Backfill** (`--backfill`): walks every bill with live text or index rows, in bill id order,
  BATCH bills a round, one connection, with `--pause` seconds between rounds. `--dry-run`
  counts the versions it would index, update and drop, reading no text.

Connects as the normalizer (rule 2) through the text runners' leased connection, so a long read
from object storage gives the connection back (decision 0366).
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from kestrel_ingest.text.fetch import _each

KIND = "index_text"
PRIORITY = 7
CHUNKER = 1  # bump to index every text again with a new chunking
CHUNK_WORDS = 4_000
OVERLAP_WORDS = 40
MAX_CHUNKS = 250
# Bills a backfill round reads, and the most text one insert statement sends.
BATCH = 200
MAX_STATEMENT_BYTES = 8_000_000
READ_THREADS = 8

_WORD = re.compile(r"\S+")


class _Reader(Protocol):
    def get(self, key: str) -> bytes: ...


# --- Chunks -------------------------------------------------------------------------------------


def chunks(text: str) -> list[tuple[int, int]]:
    """The (start, end) character ranges of the text's chunks: CHUNK_WORDS words each, the next
    starting OVERLAP_WORDS words before the end of the one before, at most MAX_CHUNKS. A text
    with no words has none."""
    spans = [(m.start(), m.end()) for m in _WORD.finditer(text)]
    out: list[tuple[int, int]] = []
    step = CHUNK_WORDS - OVERLAP_WORDS
    i = 0
    while i < len(spans) and len(out) < MAX_CHUNKS:
        last = min(i + CHUNK_WORDS, len(spans)) - 1
        out.append((spans[i][0], spans[last][1]))
        if last == len(spans) - 1:
            break
        i += step
    return out


# --- The bill page's version order (apps/web/lib/data/versions.ts, decision 0392) ---------------

_LAW = re.compile(
    r"\b(public law|private law|session law|chapter(ed)?|became law|signed by (the )?governor)\b",
    re.I,
)
_ENROLLED = re.compile(r"\benroll|^enr\b", re.I)
_ENGROSSED = re.compile(
    r"\bengross|\b(received|passed) in (the )?(house|senate)\b|^E\d?S*[HS](B|JM|JR|CR|R)\b", re.I
)
_SUBSTITUTE = re.compile(
    r"\bsubstitute\b|\breported\b|\bcommittee\b|^\d?S[HS](B|JM|JR|CR|R)\b", re.I
)
_INTRODUCED = re.compile(r"\bintroduc|^original\b|\bas filed\b|\bprefiled\b", re.I)


def label_stage(label: str) -> int | None:
    """`labelStage`: 0 introduced, 1 substitute or reported, 2 engrossed or passed a chamber, 3
    enrolled, 4 chaptered or law; None when the label names none."""
    s = label.strip()
    for stage, pattern in ((4, _LAW), (3, _ENROLLED), (2, _ENGROSSED), (1, _SUBSTITUTE)):
        if pattern.search(s):
            return stage
    return 0 if _INTRODUCED.search(s) else None


@dataclass(frozen=True)
class Version:
    id: str
    bill_id: str
    label: str
    ordinal: int
    version_date: date | None
    text_sha256: bytes | None
    text_object_key: str | None


def order_versions(versions: Sequence[Version]) -> list[Version]:
    """`orderVersions`: oldest first, by stage, then date, then the source's ordinal. An undated
    version takes the date of the one before it in the source's order; before enrollment a
    version keeps the furthest stage seen so far, and an unnamed label its neighbour's."""
    by_source = sorted(versions, key=lambda v: v.ordinal)
    reached = 0
    last_day = ""
    keys: dict[str, tuple[int, str, int]] = {}
    for v in by_source:
        last_day = v.version_date.isoformat() if v.version_date is not None else last_day
        own = label_stage(v.label)
        if own is not None and own >= 3:
            stage = own
        else:
            reached = max(reached, own if own is not None else reached)
            stage = reached
        keys[v.id] = (stage, last_day, v.ordinal)
    return sorted(by_source, key=lambda v: keys[v.id])


def latest_with_text(versions: Sequence[Version]) -> str | None:
    """The id of the newest version with text (`pickVersion` with no version named)."""
    with_text = [v for v in order_versions(versions) if v.text_object_key is not None]
    return with_text[-1].id if with_text else None


# --- Indexing ----------------------------------------------------------------------------------


@dataclass
class Counts:
    bills: int = 0
    indexed: int = 0  # versions whose text was read and indexed
    chunks: int = 0
    text_bytes: int = 0
    updated: int = 0  # versions whose copied columns changed, text unchanged
    dropped: int = 0  # versions whose rows were deleted
    same: int = 0
    skipped: int = 0  # versions that changed while they were read; their job runs again
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def add(self, other: Counts) -> None:
        for k, v in vars(other).items():
            if k == "errors":
                self.errors += v
            else:
                setattr(self, k, getattr(self, k) + v)


_VERSIONS = """
select v.id::text, v.bill_id::text, v.version_label, v.ordinal, v.version_date, v.text_sha256,
       v.text_object_key, b.stage, b.session_id::text
from core.bill_versions v
join core.bills b on b.id = v.bill_id
where v.bill_id = any(%s::uuid[]) and v.removed_at is null and b.removed_at is null
"""

_INDEXED = """
select version_id::text, bill_id::text, text_sha256, chunker, latest, stage,
       session_id::text, version_date, ordinal, count(*)
from core.bill_text_search
where bill_id = any(%s::uuid[])
group by 1, 2, 3, 4, 5, 6, 7, 8, 9
"""


@dataclass(frozen=True)
class _Want:
    version: Version
    stage: str
    session_id: str
    latest: bool

    def meta(self) -> tuple[Any, ...]:
        v = self.version
        return (self.stage, self.session_id, v.version_date, v.ordinal, self.latest)


@dataclass
class _Plan:
    read: list[_Want] = field(default_factory=list)  # (re)index from the text
    update: list[_Want] = field(default_factory=list)  # copied columns only
    drop: list[str] = field(default_factory=list)  # version ids
    same: int = 0
    # Each bill's live versions with text, as read: (id, text hash), to check before writing.
    seen: dict[str, set[tuple[str, bytes]]] = field(default_factory=dict)


def _plan(cur: Any, bill_ids: list[str]) -> _Plan:
    cur.execute(_VERSIONS, (bill_ids,))
    by_bill: dict[str, list[tuple[Version, str, str]]] = {}
    for r in cur.fetchall():
        v = Version(str(r[0]), str(r[1]), r[2], int(r[3]), r[4], _b(r[5]), r[6])
        by_bill.setdefault(v.bill_id, []).append((v, str(r[7]), str(r[8])))
    cur.execute(_INDEXED, (bill_ids,))
    have = {
        str(r[0]): (_b(r[2]), r[3], (str(r[5]), str(r[6]), r[7], int(r[8]), bool(r[4])))
        for r in cur.fetchall()
    }
    plan = _Plan()
    wanted: set[str] = set()
    for bill, rows in by_bill.items():
        latest = latest_with_text([v for v, _, _ in rows])
        plan.seen[bill] = {
            (v.id, v.text_sha256)
            for v, _, _ in rows
            if v.text_object_key is not None and v.text_sha256 is not None
        }
        for v, stage, session in rows:
            if v.text_object_key is None or v.text_sha256 is None:
                continue
            wanted.add(v.id)
            w = _Want(v, stage, session, v.id == latest)
            old = have.get(v.id)
            if old is None or old[0] != v.text_sha256 or old[1] != CHUNKER:
                plan.read.append(w)
            elif old[2] != w.meta():
                plan.update.append(w)
            else:
                plan.same += 1
    plan.drop = sorted(set(have) - wanted)
    return plan


def _b(value: Any) -> bytes | None:
    return None if value is None else bytes(value)


def _read(store: _Reader, wants: list[_Want], threads: int) -> list[str | Exception]:
    def one(w: _Want) -> str:
        assert w.version.text_object_key is not None
        return store.get(w.version.text_object_key).decode("utf-8")

    return list(_each(one, wants, threads))


def index_bills(
    conn: Any,
    store: _Reader,
    bill_ids: Sequence[str],
    *,
    dry_run: bool = False,
    threads: int = READ_THREADS,
) -> Counts:
    """Bring the index of these bills up to date with their live versions. Returns the counts.

    Reads with no transaction open while it reads object storage, then writes in one
    transaction that first checks each bill's versions are still the ones it read; a bill whose
    versions changed meanwhile is left alone, because the change queued a job of its own."""
    counts = Counts(bills=len(bill_ids))
    if not bill_ids:
        return counts
    ids = sorted({str(b) for b in bill_ids})
    cur = conn.cursor()
    plan = _plan(cur, ids)
    conn.commit()
    counts.same = plan.same
    if dry_run:
        counts.indexed, counts.updated, counts.dropped = (
            len(plan.read),
            len(plan.update),
            len(plan.drop),
        )
        return counts
    if not (plan.read or plan.update or plan.drop):
        return counts
    texts = _read(store, plan.read, threads)
    rows: list[tuple[_Want, int, int, int, str]] = []  # want, chunk, start, end, chunk text
    failed: set[str] = set()
    for w, text in zip(plan.read, texts, strict=True):
        if isinstance(text, Exception):
            counts.failed += 1
            counts.errors.append(f"{w.version.id}: {type(text).__name__}: {text}"[:300])
            failed.add(w.version.id)
            continue
        text = text.replace("\x00", "")
        counts.text_bytes += len(text.encode("utf-8"))
        for n, (a, b) in enumerate(chunks(text)):
            rows.append((w, n, a, b, text[a:b]))

    # Under each bill's lock (the one a text publish holds), check the bill's versions are the
    # ones read; a bill whose versions changed is skipped.
    cur.execute(
        "select count(pg_advisory_xact_lock(hashtextextended('bill-text:' || b, 0)))"
        " from unnest(%s::text[]) b",
        (ids,),
    )
    cur.execute(
        "select v.bill_id::text, v.id::text, v.text_sha256 from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id and b.removed_at is null"
        " where v.bill_id = any(%s::uuid[]) and v.removed_at is null"
        " and v.text_object_key is not null and v.text_sha256 is not null",
        (ids,),
    )
    now: dict[str, set[tuple[str, bytes]]] = {}
    for b, v, sha in cur.fetchall():
        now.setdefault(str(b), set()).add((str(v), bytes(sha)))
    moved = {b for b in ids if now.get(b, set()) != plan.seen.get(b, set())}
    stale_versions = {w.version.id for w in plan.read + plan.update if w.version.bill_id in moved}
    counts.skipped = len(stale_versions)

    drop = [v for v in plan.drop if v not in stale_versions]
    reindex = [
        w for w in plan.read if w.version.bill_id not in moved and w.version.id not in failed
    ]
    if drop or reindex:
        cur.execute(
            "delete from core.bill_text_search where version_id = any(%s::uuid[])",
            (drop + [w.version.id for w in reindex],),
        )
    counts.dropped = len(drop)
    keep = [r for r in rows if r[0].version.bill_id not in moved]
    _insert(cur, keep)
    counts.indexed = len(reindex)
    counts.chunks = len(keep)
    update = [w for w in plan.update if w.version.bill_id not in moved]
    if update:
        cur.execute(
            "update core.bill_text_search t set stage = b.stage, session_id = b.session_id,"
            " version_date = x.d, ordinal = x.o, latest = x.l"
            " from unnest(%s::uuid[], %s::text[], %s::uuid[], %s::date[], %s::smallint[],"
            " %s::boolean[]) x(v, j, s, d, o, l), core.bills b"
            " where t.version_id = x.v and b.id = t.bill_id",
            (
                [w.version.id for w in update],
                [w.stage for w in update],
                [w.session_id for w in update],
                [w.version.version_date for w in update],
                [w.version.ordinal for w in update],
                [w.latest for w in update],
            ),
        )
    counts.updated = len(update)
    conn.commit()
    return counts


def _insert(cur: Any, rows: list[tuple[_Want, int, int, int, str]]) -> None:
    """Insert the chunks, parsed by `to_tsvector` in the statement, a few megabytes at a time."""
    start = 0
    while start < len(rows):
        size, end = 0, start
        while end < len(rows) and (end == start or size + len(rows[end][4]) <= MAX_STATEMENT_BYTES):
            size += len(rows[end][4])
            end += 1
        part = rows[start:end]
        cur.execute(
            "insert into core.bill_text_search (version_id, chunk, bill_id, stage,"
            " session_id, version_date, ordinal, latest, text_sha256, chunker, char_start,"
            " char_end, doc)"
            " select v, n, x.b, bill.stage, bill.session_id, d, o, l, h, %s, a, e,"
            " to_tsvector('english', t)"
            " from unnest(%s::uuid[], %s::smallint[], %s::uuid[], %s::text[], %s::uuid[],"
            " %s::date[], %s::smallint[], %s::boolean[], %s::bytea[], %s::int[], %s::int[],"
            " %s::text[]) x(v, n, b, j, s, d, o, l, h, a, e, t)"
            # The bill's stage and session as they are now, not as first read.
            " join core.bills bill on bill.id = x.b",
            (
                CHUNKER,
                [w.version.id for w, *_ in part],
                [n for _, n, *_ in part],
                [w.version.bill_id for w, *_ in part],
                [w.stage for w, *_ in part],
                [w.session_id for w, *_ in part],
                [w.version.version_date for w, *_ in part],
                [w.version.ordinal for w, *_ in part],
                [w.latest for w, *_ in part],
                [w.version.text_sha256 for w, *_ in part],
                [a for _, _, a, _, _ in part],
                [e for _, _, _, e, _ in part],
                [t for *_, t in part],
            ),
        )
        start = end


# --- Backfill ----------------------------------------------------------------------------------

# Bills with live text or index rows, in id order from a cursor, optionally one legislature's.
_BILLS = """
select b.id::text from core.bills b
where b.id > %s::uuid and (%s::text is null or b.jurisdiction_id = %s)
  and (exists (select 1 from core.bill_versions v where v.bill_id = b.id
               and v.text_sha256 is not null and v.removed_at is null)
       or exists (select 1 from core.bill_text_search t where t.bill_id = b.id))
order by b.id limit %s
"""

_FIRST = "00000000-0000-0000-0000-000000000000"


def backfill(
    conn: Any,
    store: _Reader,
    *,
    jurisdiction: str | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    pause: float = 0.0,
    batch: int = BATCH,
) -> Counts:
    """Index every bill with live text or index rows (one legislature's with `jurisdiction`),
    `batch` bills a round in bill id order, at most `limit` bills."""
    total = Counts()
    after = _FIRST
    while limit is None or total.bills < limit:
        size = batch if limit is None else min(batch, limit - total.bills)
        cur = conn.cursor()
        cur.execute(_BILLS, (after, jurisdiction, jurisdiction, size))
        found = [str(r[0]) for r in cur.fetchall()]
        conn.commit()
        if not found:
            break
        after = found[-1]
        total.add(index_bills(conn, store, found, dry_run=dry_run))
        if pause:
            time.sleep(pause)
    return total


# --- Jobs --------------------------------------------------------------------------------------


def queue_index(cur: Any, bill_ids: Sequence[str]) -> int:
    """Queue an index_text job for each bill (deduplicated while one waits)."""
    if not bill_ids:
        return 0
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " select %s, jsonb_build_object('bill_id', b), %s || b, %s"
        " from unnest(%s::text[]) b on conflict do nothing",
        (KIND, f"{KIND}:", PRIORITY, [str(b) for b in bill_ids]),
    )
    return int(cur.rowcount)


def handlers(conn: Any, store: _Reader) -> dict[str, Any]:
    from kestrel_ingest.jobs import Job, PermanentJobError

    def on_index(job: Job) -> None:
        bill_id = job.payload.get("bill_id")
        if not isinstance(bill_id, str):
            raise PermanentJobError("no bill_id")
        c = index_bills(conn, store, [bill_id])
        if c.failed:
            raise RuntimeError("; ".join(c.errors))

    return {KIND: on_index}


def run_jobs(conn: Any, store: _Reader, limit: int = 5000) -> dict[str, int]:
    from kestrel_ingest.jobs import run_pending

    return run_pending(conn, handlers(conn, store), limit=limit)


def _print(c: Counts, dry_run: bool) -> None:
    verb = "would index" if dry_run else "indexed"
    print(
        f"bills {c.bills}; {verb} {c.indexed} versions ({c.chunks} chunks,"
        f" {c.text_bytes / 1e6:.1f} MB of text); updated {c.updated}; dropped {c.dropped};"
        f" same {c.same}; skipped {c.skipped}; failed {c.failed}"
    )
    for e in c.errors[:20]:
        print(f"  {e}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--backfill", action="store_true", help="walk every bill with text")
    mode.add_argument("--jobs", action="store_true", help="run the pending index_text jobs")
    parser.add_argument("--jurisdiction", help="backfill one two-letter state code (or us)")
    parser.add_argument("--limit", type=int, help="at most this many bills (or jobs)")
    parser.add_argument("--dry-run", action="store_true", help="count, read no text, write nothing")
    parser.add_argument("--pause", type=float, default=0.0, help="seconds between rounds")
    parser.add_argument(
        "--for", dest="duration", type=float, help="poll jobs for this many seconds"
    )
    args = parser.parse_args(argv)

    from kestrel_ingest.text.backfill import jurisdiction_id
    from kestrel_ingest.text.worker import _normalizer_url, _store, leased

    conn, store = leased(_normalizer_url()), _store()
    try:
        if args.jobs:
            if args.duration:
                from kestrel_ingest.jobs import poll

                poll(
                    lambda: run_jobs(conn, store, limit=args.limit or 5000), duration=args.duration
                )
                return 0
            print(f"index_text jobs: {run_jobs(conn, store, limit=args.limit or 5000)}")
            return 0
        jur = jurisdiction_id(args.jurisdiction) if args.jurisdiction else None
        started = time.monotonic()
        c = backfill(
            conn, store, jurisdiction=jur, limit=args.limit, dry_run=args.dry_run, pause=args.pause
        )
        _print(c, args.dry_run)
        print(f"took {time.monotonic() - started:.0f} s")
    finally:
        conn.close()
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
