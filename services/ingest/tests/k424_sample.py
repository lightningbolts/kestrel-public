"""The local sample K-424 (decision 0482) timed bill text search on. Not a test: run it by hand.

    uv run python tests/k424_sample.py --dsn postgres://kestrel:kestrel@localhost:55424/k424 \\
        --bills 135000 --procs 4

Builds bills, versions and `core.bill_text_search` rows shaped like production on 2026-12-03
(1,037,941 chunks for 842,149 versions of 432,508 bills): 1 to 4 versions a bill (mean 1.9),
each version's text drawn line by line, at random, from the text of the 85 recorded PDFs under
tests/fixtures (read with `read_text`, as the text job reads them), with a log-normal length of
median 660 words and mean about 1,800 (production's median 3 and mean 8.3 pages at about 220
words a page), cut into chunks and parsed by `to_tsvector` exactly as `search_index._insert`
does. Versions fall in nine two-year sessions from 2009 to 2026, more in recent ones, and 4% have
no date. Writes as the superuser with triggers off (`session_replication_role = replica`), so no
`index_text` job is queued. Deterministic for a given --seed.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import random
import sys
from datetime import date, timedelta
from multiprocessing import Pool
from pathlib import Path
from typing import Any

import pg8000.dbapi

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kestrel_ingest.text.search_index import CHUNKER, chunks  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
JURISDICTIONS = 10
YEARS = list(range(2009, 2027, 2))  # session start years
LAST_DAY = date(2026, 12, 1)
STAGES = ["introduced", "in_committee", "passed_origin", "passed_both", "enacted", "dead"]


def _connect(dsn: str) -> Any:
    rest = dsn.split("://", 1)[1]
    cred, hostdb = rest.split("@", 1)
    user, password = cred.split(":", 1)
    hostport, database = hostdb.split("/", 1)
    host, port = hostport.split(":", 1)
    return pg8000.dbapi.connect(
        user=user, password=password, host=host, port=int(port), database=database
    )


def fixture_lines() -> list[str]:
    cache = Path("/tmp/k424-lines.txt")
    if cache.exists():
        return cache.read_text().split("\n")
    from kestrel_ingest.text.fetch import read_text

    out: list[str] = []
    for p in sorted(FIXTURES.rglob("*.pdf")):
        try:
            text = read_text(f"https://example.test/{p.name}", p.read_bytes(), "application/pdf")
        except Exception:
            continue
        for line in text.text.splitlines():
            line = " ".join(line.split())
            if len(line.split()) >= 3:
                out.append(line)
    cache.write_text("\n".join(out))
    return out


def make_text(rng: random.Random, lines: list[str]) -> str:
    words = int(min(300_000, max(20, rng.lognormvariate(math.log(660), 1.43))))
    out: list[str] = []
    n = 0
    while n < words:
        line = lines[rng.randrange(len(lines))]
        out.append(line)
        n += line.count(" ") + 1
    return "\n".join(out)


def build_rows(dsn: str, bills: int, seed: int) -> None:
    """Jurisdictions, sessions, bills and versions (no text rows yet)."""
    c = _connect(dsn)
    cur = c.cursor()
    cur.execute("set session_replication_role = replica")
    rng = random.Random(seed)
    for j in range(JURISDICTIONS):
        jid = f"ocd-jurisdiction/test:k424-{j}/government"
        cur.execute(
            "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
            " values (%s, 'state', %s, %s, 'America/Los_Angeles', 'Test Legislature')"
            " on conflict do nothing",
            (jid, f"K424 {j}", f"k{j}"),
        )
        for y in YEARS:
            cur.execute(
                "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                " bill_numbering, start_date) values (%s, %s, %s, 'biennium', true, %s)",
                (jid, f"{y}-{y + 1}", f"{y}-{y + 1}", date(y, 1, 10)),
            )
    cur.execute(
        "select s.id::text, s.jurisdiction_id, s.start_date from core.sessions s"
        " where s.jurisdiction_id like 'ocd-jurisdiction/test:k424-%%'"
    )
    sessions = cur.fetchall()
    weights = [1.35 ** YEARS.index(s[2].year) for s in sessions]
    bill_rows: list[tuple[Any, ...]] = []
    version_rows: list[tuple[Any, ...]] = []
    for b in range(bills):
        sid, jid, start = rng.choices(sessions, weights)[0]
        bill_rows.append((jid, sid, b + 1, f"HB {b + 1}", rng.choice(STAGES)))
        n = rng.choices([1, 2, 3, 4], [45, 30, 15, 10])[0]
        day = start + timedelta(days=rng.randrange(0, 700))
        for i in range(n):
            day = day + timedelta(days=rng.randrange(0, 60))
            if day > LAST_DAY:  # a session still running: a day in the last 330
                day = LAST_DAY - timedelta(days=rng.randrange(0, 330))
            version_rows.append((b, i + 1, None if rng.random() < 0.04 else day))
    ids: list[str] = []
    for k in range(0, len(bill_rows), 5000):
        part = bill_rows[k : k + 5000]
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at)"
            " select j, s, 'HB', n, i, 'K424 sample bill ' || i, st, '\\x00', now()"
            " from unnest(%s::text[], %s::uuid[], %s::int[], %s::text[], %s::text[])"
            " with ordinality x(j, s, n, i, st, o) order by o returning id::text",
            tuple(list(col) for col in zip(*part, strict=True)),
        )
        ids += [r[0] for r in cur.fetchall()]
    for k in range(0, len(version_rows), 5000):
        part = version_rows[k : k + 5000]
        cur.execute(
            "insert into core.bill_versions (bill_id, source_version_key, version_label,"
            " version_date, ordinal, url, text_sha256, text_object_key)"
            " select b, 'v' || o, case when o = 1 then 'Original' else 'Substitute' end, d, o,"
            " 'https://example.test/k424/' || b || '/' || o,"
            " sha256(convert_to(b || ':' || o, 'UTF8')),"
            " 'text/k424'"
            " from unnest(%s::uuid[], %s::int[], %s::date[]) x(b, o, d)",
            (
                [ids[b] for b, _, _ in part],
                [o for _, o, _ in part],
                [d for _, _, d in part],
            ),
        )
    c.commit()
    c.close()


def _index(args: tuple[str, int, int, int]) -> int:
    """Index the versions whose bill falls in shard `shard` of `shards`."""
    dsn, shard, shards, seed = args
    lines = fixture_lines()
    c = _connect(dsn)
    cur = c.cursor()
    cur.execute("set session_replication_role = replica")
    cur.execute(
        "select v.id::text, v.bill_id::text, b.stage, b.session_id::text, v.version_date,"
        " v.ordinal, v.ordinal = max(v.ordinal) over (partition by v.bill_id)"
        " from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.title like 'K424 sample bill %%'"
        " and abs(hashtext(v.bill_id::text)) %% %s = %s"
        " and not exists (select 1 from core.bill_text_search t where t.version_id = v.id)"
        " order by v.id",
        (shards, shard),
    )
    versions = cur.fetchall()
    c.commit()
    rows: list[tuple[Any, ...]] = []
    total = 0
    size = 0
    for vid, bid, stage, sid, vdate, ordinal, latest in versions:
        rng = random.Random(f"{seed}:{vid}")
        text = make_text(rng, lines)
        sha = hashlib.sha256(text.encode()).digest()
        for n, (a, e) in enumerate(chunks(text)):
            rows.append((vid, n, bid, stage, sid, vdate, ordinal, latest, sha, a, e, text[a:e]))
            size += e - a
        if size > 4_000_000:
            total += _flush(cur, rows)
            c.commit()
            rows, size = [], 0
    total += _flush(cur, rows)
    c.commit()
    c.close()
    return total


def _flush(cur: Any, rows: list[tuple[Any, ...]]) -> int:
    if not rows:
        return 0
    cols = list(zip(*rows, strict=True))
    cur.execute(
        "insert into core.bill_text_search (version_id, chunk, bill_id, stage, session_id,"
        " version_date, ordinal, latest, text_sha256, chunker, char_start, char_end, doc)"
        " select v, n, b, j, s, d, o, l, h, %s, a, e, to_tsvector('english', t)"
        " from unnest(%s::uuid[], %s::smallint[], %s::uuid[], %s::text[], %s::uuid[],"
        " %s::date[], %s::smallint[], %s::boolean[], %s::bytea[], %s::int[], %s::int[],"
        " %s::text[]) x(v, n, b, j, s, d, o, l, h, a, e, t)",
        (CHUNKER, *[list(col) for col in cols]),
    )
    return len(rows)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dsn", required=True)
    p.add_argument("--bills", type=int, default=135_000)
    p.add_argument("--procs", type=int, default=4)
    p.add_argument("--seed", type=int, default=424)
    p.add_argument("--skip-rows", action="store_true", help="bills and versions already exist")
    a = p.parse_args()
    fixture_lines()
    if not a.skip_rows:
        build_rows(a.dsn, a.bills, a.seed)
    with Pool(a.procs) as pool:
        n = sum(pool.map(_index, [(a.dsn, s, a.procs, a.seed) for s in range(a.procs)]))
    print(f"{n} chunks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
