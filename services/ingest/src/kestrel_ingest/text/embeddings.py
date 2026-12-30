"""K-857. CPU-only policy matching. Run this worker separately from text downloads."""

from __future__ import annotations

import argparse
import json
import os
import time
from contextlib import closing
from importlib import import_module
from typing import Any, Protocol

from kestrel_ingest.db import connect
from kestrel_ingest.jobs import Job, run_pending

KIND = "embed_bill"
RECHECK = "policy_recheck"
MODEL_VERSION = "k857-bge-small-v1"
THRESHOLD = 0.85
# Backfill jobs arrive at priority 8 (text.backfill.PRIORITY); skip neighbor recheck fan-out
# during bulk backfills and cap HNSW iterative scans so Postgres stays responsive for web reads
# (decision 0772).
BACKFILL_PRIORITY = 8
MAX_SCAN_TUPLES = 2000
DEFAULT_PAUSE = 0.15


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]: ...


class Reader(Protocol):
    def get(self, key: str) -> bytes: ...


class Bge:
    def __init__(self) -> None:
        # Only the optional worker image installs FastEmbed. One session per process.
        self.model = import_module("fastembed").TextEmbedding(
            model_name="BAAI/bge-small-en-v1.5",
            cache_dir=os.environ.get("FASTEMBED_CACHE_PATH", "/var/lib/kestrel/fastembed"),
            providers=["CPUExecutionProvider"],
            threads=1,
        )

    def embed(self, text: str) -> list[float]:
        return list(map(float, next(self.model.embed([text]))))


def prefix(title: str, text: str) -> str:
    # BGE's 512 wordpiece window includes the title. Bound work even on omnibus bills.
    return " ".join(title.split() + text[:16000].split(maxsplit=350)[:350])


def queue_newest(cur: Any, version_ids: list[str]) -> None:
    """A late fetch of an older print cannot change the bill's embedding."""
    cur.execute(
        """insert into ingest.jobs (kind, payload, dedupe_key)
           select 'embed_bill', jsonb_build_object('bill_id', v.bill_id, 'priority', 5),
                  'embed_bill:' || v.bill_id::text
           from core.bill_versions v
           where v.id = any(%s::uuid[]) and v.id = (
             select n.id from core.bill_versions n
             where n.bill_id = v.bill_id and n.removed_at is null and n.text_object_key is not null
             order by n.ordinal desc, n.version_date desc nulls last, n.id limit 1
           )
           order by v.bill_id on conflict do nothing""",
        (version_ids,),
    )


def queue_many(cur: Any, ids: list[str], priority: int = 5, kind: str = KIND) -> int:
    if not ids:
        return 0
    cur.execute(
        """insert into ingest.jobs (kind, payload, dedupe_key, priority)
           select %s, jsonb_build_object('bill_id', b, 'priority', %s::int), %s || b, %s
           from unnest(%s::text[]) with ordinality x(b,i) order by i on conflict do nothing""",
        (kind, priority, kind + ":", priority, ids),
    )
    return int(cur.rowcount)


# Separate nearest-neighbor scans so the larger group cannot crowd out the smaller.
# Keep the bare distance operator under LIMIT for HNSW. Rank ties by bill id.
_MATCH = """
with candidates as (
  select g.same, c.*
  from ml.bill_embeddings a
  join core.bills src on src.id = a.bill_id
  cross join (values (true), (false)) g(same)
  cross join lateral (
    select e.bill_id, e.embedding <=> a.embedding as distance
    from ml.bill_embeddings e join core.bills b on b.id = e.bill_id
    where e.bill_id <> a.bill_id and e.model_version = a.model_version
      and b.removed_at is null and (b.jurisdiction_id = src.jurisdiction_id) = g.same
      and not exists (select 1 from core.related_bills r
        where r.bill_id = a.bill_id and r.related_bill_id = e.bill_id)
      and not exists (select 1 from core.related_bills r
        where r.bill_id = e.bill_id and r.related_bill_id = a.bill_id)
    order by e.embedding <=> a.embedding limit 10
  ) c
  where a.bill_id = %s
), wanted as (
  select bill_id, same, (1 - distance)::real as score,
         row_number() over (partition by same order by distance, bill_id) as rank
  from candidates where 1 - distance >= %s
), removed as (
  delete from ml.policy_matches m where m.bill_id = %s
    and not exists (select from wanted w where w.bill_id = m.related_bill_id)
)
insert into ml.policy_matches as m (bill_id, related_bill_id, same_jurisdiction, rank, similarity)
select %s, bill_id, same, rank, score from wanted
on conflict (bill_id, related_bill_id) do update
set rank = excluded.rank, similarity = excluded.similarity,
    same_jurisdiction = excluded.same_jurisdiction, computed_at = now()
where (m.rank, m.similarity, m.same_jurisdiction) is distinct from
      (excluded.rank, excluded.similarity, excluded.same_jurisdiction)
"""


def process(
    ml: Any,
    store: Reader,
    model: Embedder,
    bill: str,
    *,
    recheck: bool = False,
    priority: int = 5,
    embed_only: bool = False,
) -> None:
    cur = ml.cursor()
    neighbors: set[str] = set()
    if not recheck:
        cur.execute(
            """select v.id, v.text_object_key, b.title,
                      e.version_id = v.id and e.model_version = %s
               from core.bill_versions v join core.bills b on b.id = v.bill_id
               left join ml.bill_embeddings e on e.bill_id = v.bill_id
               where v.bill_id = %s and v.text_object_key is not null
                 and v.removed_at is null and b.removed_at is null
               order by v.ordinal desc, v.version_date desc nulls last, v.id limit 1""",
            (MODEL_VERSION, bill),
        )
        row = cur.fetchone()
        ml.commit()
        if not row or row[3]:
            return
        version, key, title, _ = row
        vector = model.embed(prefix(title, store.get(key).decode()))
        cur.execute(
            """insert into ml.bill_embeddings (bill_id, version_id, model_version, embedding,
                  matched_at)
               values (%s, %s, %s, %s::halfvec, null)
               on conflict (bill_id) do update set version_id = excluded.version_id,
               model_version = excluded.model_version, embedding = excluded.embedding,
               matched_at = null""",
            (bill, version, MODEL_VERSION, json.dumps(vector)),
        )
        if embed_only:
            ml.commit()
            return
        # Include former matches and bills that still point at the old version.
        cur.execute(
            """select related_bill_id from ml.policy_matches where bill_id = %s
               union select bill_id from ml.policy_matches where related_bill_id = %s""",
            (bill, bill),
        )
        neighbors.update(str(r[0]) for r in cur.fetchall())

    cur.execute("set local hnsw.iterative_scan = strict_order")
    cur.execute(f"set local hnsw.max_scan_tuples = {MAX_SCAN_TUPLES}")
    cur.execute(_MATCH, (bill, THRESHOLD, bill, bill))
    cur.execute("update ml.bill_embeddings set matched_at = now() where bill_id = %s", (bill,))
    if not recheck and priority < BACKFILL_PRIORITY:
        cur.execute("select related_bill_id from ml.policy_matches where bill_id = %s", (bill,))
        neighbors.update(str(r[0]) for r in cur.fetchall())
        queue_many(cur, sorted(neighbors), priority, RECHECK)
    ml.commit()


def queue_missing_matches(ml: Any, *, limit: int | None = None) -> int:
    """Queue `policy_recheck` at backfill priority for bills embedded at MODEL_VERSION whose
    `matched_at` is still null (decision 0775). Uses the `bill_embeddings_unmatched` partial
    index and never re-queues bills that matched zero neighbors."""
    sql = """select e.bill_id::text
             from ml.bill_embeddings e
             join core.bills b on b.id = e.bill_id and b.removed_at is null
             where e.model_version = %s and e.matched_at is null
               and not exists (
                 select 1 from ingest.jobs j
                 where j.kind = %s and j.dedupe_key = %s || e.bill_id::text
                   and j.status in ('pending', 'running')
               )
             order by e.bill_id"""
    params: list[Any] = [MODEL_VERSION, RECHECK, RECHECK + ":"]
    if limit is not None:
        sql += " limit %s"
        params.append(limit)
    cur = ml.cursor()
    cur.execute(sql, tuple(params))
    ids = [str(r[0]) for r in cur.fetchall()]
    ml.commit()
    queued = 0
    for start in range(0, len(ids), 1000):
        queued += queue_many(cur, ids[start : start + 1000], BACKFILL_PRIORITY, RECHECK)
        ml.commit()
    return queued


def auto_queue_matches_if_drained(ml: Any, *, limit: int) -> int:
    """Once no `embed_bill` jobs remain pending or running, queue up to `limit` unmatched
    embedded bills for `policy_recheck` automatically (decision 0775)."""
    cur = ml.cursor()
    cur.execute(
        "select exists (select 1 from ingest.jobs where kind = %s"
        " and status in ('pending', 'running'))",
        (KIND,),
    )
    row = cur.fetchone()
    ml.commit()
    if row and row[0]:
        return 0
    return queue_missing_matches(ml, limit=limit)


def main() -> None:
    from kestrel_ingest.text.worker import _normalizer_url, _store

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=400)
    parser.add_argument("--pause", type=float, default=DEFAULT_PAUSE)
    parser.add_argument(
        "--backfill-embed-only",
        action="store_true",
        help="insert vectors without HNSW matching for backfill-priority jobs (priority >= 8)",
    )
    parser.add_argument(
        "--queue-matches",
        action="store_true",
        help="queue policy_recheck for embedded bills with no policy_matches rows yet, then exit",
    )
    args = parser.parse_args()
    if args.queue_matches:
        with closing(connect(os.environ["KESTREL_ML_DATABASE_URL"])) as ml:
            queued = queue_missing_matches(ml, limit=args.limit if args.limit > 0 else None)
            print(f"queued {queued} {RECHECK} jobs")
        return
    store, model = _store(), Bge()
    with (
        closing(connect(_normalizer_url())) as jobs,
        closing(connect(os.environ["KESTREL_ML_DATABASE_URL"])) as ml,
    ):

        def handle(job: Job) -> None:
            priority = job.payload["priority"]
            try:
                process(
                    ml,
                    store,
                    model,
                    job.payload["bill_id"],
                    recheck=job.kind == RECHECK,
                    priority=priority,
                    embed_only=args.backfill_embed_only and priority >= BACKFILL_PRIORITY,
                )
            except Exception:
                ml.rollback()
                raise
            if args.pause > 0:
                time.sleep(args.pause)

        counts = run_pending(jobs, {KIND: handle, RECHECK: handle}, limit=args.limit)
        total = sum(counts.values())
        if args.backfill_embed_only and total < args.limit:
            queued = auto_queue_matches_if_drained(ml, limit=args.limit)
            if queued and total == 0:
                counts = run_pending(jobs, {KIND: handle, RECHECK: handle}, limit=args.limit)
        print(counts)


if __name__ == "__main__":
    main()
