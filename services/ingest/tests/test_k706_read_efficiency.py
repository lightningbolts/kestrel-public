"""K-706 (decision 0687): the text jobs stop their whole-table disk reads.

Production's database ran out of disk read budget on 2026-12-09. These tests pin each fix:

* The neighbour-diff delete has no join, so no plan the planner picks can read
  core.bill_version_diffs other than through its primary key, under a generic plan (pg8000 and
  Supavisor reuse prepared statements). The old delete joined an unnest of the pairs and, once
  the planner preferred a hash join, read the whole table and every diff_versions job.
* The related-bills candidate read sends only the candidates that qualify, with no signature,
  and gives the same matches as the old read; a bill whose signature did not change is skipped,
  while a match's recheck still runs.
* `raise_open` reads, in one statement a run, only the bills whose jobs it raises, instead of
  every bill of every current session, one statement a session.
* `bulk.seen` reads only the folders a run looks into, through an index range, and still gives
  every marker the old read gave.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import backfill, bulk, fetch, related
from test_k312_narrow_reads import two_sessions  # noqa: F401  (pytest fixture)
from wa_wslws import conftest as wa_db

# --- a scratch database, and a superuser connection to it ---------------------------------------


@pytest.fixture
def scratch() -> Iterator[str]:
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        yield name
    finally:
        wa_db.scratch_dbs.release(name)


@pytest.fixture
def db(scratch: str) -> Iterator[Any]:
    """The normalizer, the jobs' own role."""
    c = wa_db.connect(scratch)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def admin(scratch: str) -> Iterator[Any]:
    """The local superuser on the same database: seeds tables in bulk and runs ANALYZE."""
    c = pg8000.dbapi.connect(host=wa_db.HOST, database=scratch, user="kestrel", password="kestrel")
    c.autocommit = True
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def raw(tmp_path: Any) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def _rows(conn: Any, sql: str, params: Any = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    out = [tuple(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return out


class Sent:
    """A connection wrapper that records each statement and the rows it sent back."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.log: list[tuple[str, int]] = []  # (statement, rows fetched)

    def cursor(self) -> Any:
        real = self.conn.cursor()
        outer = self

        class Cur:
            rowcount = 0
            description: Any = None

            def execute(self, sql: str, params: Any = ()) -> None:
                outer.log.append((sql, 0))
                real.execute(sql, params)
                self.rowcount = real.rowcount
                self.description = real.description

            def _took(self, n: int) -> None:
                sql, had = outer.log[-1]
                outer.log[-1] = (sql, had + n)

            def fetchone(self) -> Any:
                r = real.fetchone()
                self._took(0 if r is None else 1)
                return r

            def fetchall(self) -> Any:
                rows = real.fetchall()
                self._took(len(rows))
                return rows

        return Cur()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def rows(self, marker: str) -> int:
        return sum(n for sql, n in self.log if marker in sql)

    def statements(self, marker: str) -> int:
        return sum(1 for sql, _ in self.log if marker in sql)


def _generic_plan(admin: Any, sql: str, types: list[str], args: str, *settings: str) -> str:
    """EXPLAIN of `sql` (with %s parameters of these types) as a generic plan, the plan a reused
    prepared statement runs, under the given planner settings."""
    n = 0

    def number(_: Any) -> str:
        nonlocal n
        n += 1
        return f"${n}"

    body = re.sub(r"%s", number, sql)
    cur = admin.cursor()
    cur.execute("begin")
    try:
        cur.execute("set local plan_cache_mode = force_generic_plan")
        for s in settings:
            cur.execute(f"set local {s}")
        cur.execute(f"prepare k706 ({', '.join(types)}) as {body}")
        cur.execute(f"explain execute k706 ({args})")
        return "\n".join(r[0] for r in cur.fetchall())
    finally:
        cur.execute("rollback")
        cur.execute("deallocate all")


# --- 1. the neighbour-diff delete -----------------------------------------------------------------

ZZ = "ocd-jurisdiction/country:us/state:wa/government"
OTHER = "ocd-jurisdiction/country:us/state:or/government"


def _state(db: Any, abbr: str) -> None:
    ensure_state(db, abbr)
    db.commit()


def _session(admin: Any, jurisdiction: str, identifier: str) -> str:
    cur = admin.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true) returning id",
        (jurisdiction, identifier, identifier),
    )
    return str(cur.fetchone()[0])


def _bills(admin: Any, session: str, jurisdiction: str, first: int, n: int, versions: int) -> None:
    cur = admin.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at)"
        " select %s, %s, 'SB', g, 'SB ' || g, 'A bill', 'introduced', '\\x00', now()"
        " from generate_series(%s::int, %s::int) g",
        (jurisdiction, session, first, first + n - 1),
    )
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url,"
        " text_sha256, text_object_key)"
        " select b.id, 'v' || o, 'V' || o, o, 'https://example.test/' || b.base_number || '/' || o,"
        " '\\x01', 'k706/text' from core.bills b cross join generate_series(1, %s) o"
        " where b.session_id = %s",
        (versions, session),
    )


@pytest.fixture
def diffs(db: Any, admin: Any) -> Any:
    """180,000 stored diffs (4,000 bills of 10 versions, every pair) and 50,000 jobs, 3,000 of
    them diff_versions, analyzed: a table big enough that reading it whole costs the planner."""
    _state(db, "wa")
    session = _session(admin, ZZ, "k706")
    _bills(admin, session, ZZ, 1, 4000, 10)
    cur = admin.cursor()
    cur.execute(
        "insert into core.bill_version_diffs (from_version_id, to_version_id, diff_version,"
        " words_added, words_removed, hunks)"
        " select a.id, c.id, 'x', 1, 1, '[{\"text\": \"a few words of a hunk\"}]'::jsonb"
        " from core.bill_versions a join core.bill_versions c"
        " on c.bill_id = a.bill_id and c.ordinal > a.ordinal"
    )
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, status)"
        " select 'fetch_text', '{}'::jsonb, 'fetch_text:' || gen_random_uuid(), 'done'"
        " from generate_series(1, 47000)"
    )
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, status)"
        " select 'diff_versions', '{}'::jsonb,"
        " 'diff_versions:' || gen_random_uuid() || ':' || gen_random_uuid(), 'done'"
        " from generate_series(1, 3000)"
    )
    for t in ("core.bill_version_diffs", "core.bill_versions", "ingest.jobs"):
        cur.execute(f"analyze {t}")
    return admin


# Each planner a production statistic could give: the default, and one that prefers hash joins.
PLANNERS = [(), ("enable_nestloop = off",)]


@pytest.mark.parametrize("settings", PLANNERS)
def test_the_neighbour_diff_delete_reads_only_the_key(diffs: Any, settings: tuple[str]) -> None:
    pair = "gen_random_uuid(), gen_random_uuid(), 'diff_versions:x'"
    plan = _generic_plan(
        diffs, fetch.DROP_NEIGHBOUR_DIFF, ["uuid", "uuid", "text"], pair, *settings
    )
    assert "Seq Scan" not in plan, plan
    assert "Hash" not in plan, plan
    assert "bill_version_diffs_pkey" in plan, plan
    assert "jobs_diff_versions" in plan, plan


def test_the_neighbour_diff_delete_keeps_a_requested_pair(db: Any, admin: Any) -> None:
    _state(db, "wa")
    session = _session(admin, ZZ, "k706")
    _bills(admin, session, ZZ, 1, 2, 3)
    v = {
        (int(n), int(o)): str(i)
        for i, n, o in _rows(
            db,
            "select v.id, b.base_number, v.ordinal from core.bill_versions v"
            " join core.bills b on b.id = v.bill_id",
        )
    }
    pairs = [(v[1, 1], v[1, 3]), (v[2, 1], v[2, 3])]
    kept = [(v[1, 1], v[1, 2]), (v[1, 2], v[1, 3])]
    for f, t in pairs + kept:
        _rows(
            db,
            "insert into core.bill_version_diffs (from_version_id, to_version_id, diff_version,"
            " words_added, words_removed, hunks) values (%s, %s, 'x', 0, 0, '[]')",
            (f, t),
        )
    # A reader asked for bill 2's pair: its diff_versions job keeps it (decision 0050).
    asked = f"diff_versions:{pairs[1][0]}:{pairs[1][1]}"
    _rows(
        db,
        "insert into ingest.jobs (kind, payload, dedupe_key, status)"
        " values ('diff_versions', '{}', %s, 'done')",
        (asked,),
    )
    cur = db.cursor()
    fetch.drop_neighbour_diffs(cur, pairs)
    db.commit()
    left = {
        (str(f), str(t))
        for f, t in _rows(db, "select from_version_id, to_version_id from core.bill_version_diffs")
    }
    assert left == {pairs[1], *kept}


# --- 2. related bills ---------------------------------------------------------------------------

BASE = [i * 7 + 1 for i in range(related.SIGNATURE_SIZE)]


def _sig(same: int, salt: int) -> list[int]:
    """A signature equal to BASE in its first `same` values and different in every other."""
    return BASE[:same] + [-(salt * 1000 + i) - 1 for i in range(same, related.SIGNATURE_SIZE)]


# (equal values with the bill's signature, same jurisdiction) of each other bill. 3 or more share
# the first band; 31 is just under MIN_SIMILARITY (31/126 < 0.25), 32 just over.
SHAPES = (
    [(3, True)] * 15
    + [(3, False)] * 15
    + [(10, True), (31, True), (31, False), (32, True), (32, False)]
    + [(40 + k, True) for k in range(12)]  # more than TOP in the bill's own jurisdiction
    + [(70, False), (126, False), (0, True), (0, False)]
)


@pytest.fixture
def minhash(db: Any, admin: Any) -> tuple[Any, str]:
    """A bill and the bills of SHAPES, each with a stored current signature. Returns the bill."""
    _state(db, "wa")
    _state(db, "or")
    here, there = _session(admin, ZZ, "k706"), _session(admin, OTHER, "k706")
    _bills(admin, here, ZZ, 1, 1 + len(SHAPES), 1)
    _bills(admin, there, OTHER, 1, 1 + len(SHAPES), 1)
    ids = {
        (str(j), int(n)): (str(b), str(v))
        for b, v, j, n in _rows(
            db,
            "select b.id, v.id, b.jurisdiction_id, b.base_number from core.bills b"
            " join core.bill_versions v on v.bill_id = b.id",
        )
    }
    cur = db.cursor()

    def put(bill: str, version: str, sig: list[int]) -> None:
        cur.execute(
            "insert into core.bill_minhash (bill_id, version_id, minhash_version, shingles,"
            " signature, bands) values (%s, %s, %s, 100, %s::integer[], %s::bigint[])",
            (bill, version, related.MINHASH_VERSION, sig, related.bands(sig)),
        )

    me = ids[ZZ, 1]
    put(*me, BASE)
    for k, (same, home) in enumerate(SHAPES, start=2):
        put(*ids[(ZZ, k) if home else (OTHER, k)], _sig(same, k))
    db.commit()
    return db, me[0]


# The read before K-706, and its ranking, as related_bills ran them.
OLD_CANDIDATES = (
    "select m.bill_id, m.version_id, m.signature, b.jurisdiction_id = %s"
    " from core.bill_minhash m join core.bills b on b.id = m.bill_id"
    " where m.bands && %s::bigint[] and m.bill_id <> %s and m.minhash_version = %s"
    " limit %s"
)


def _old_matches(conn: Any, bill: str, sig: list[int]) -> list[tuple[str, str, bool, float]]:
    rows = _rows(
        conn,
        OLD_CANDIDATES,
        (ZZ, related.bands(sig), bill, related.MINHASH_VERSION, related.MAX_CANDIDATES),
    )
    out = []
    for other, version, other_sig, same in rows:
        score = related.similarity(sig, other_sig)
        if score >= related.MIN_SIMILARITY:
            out.append((str(other), str(version), bool(same), score))
    out.sort(key=lambda m: (-m[3], m[0]))
    return out


def test_candidates_send_only_the_matches_and_agree_with_the_old_read(
    minhash: tuple[Any, str],
) -> None:
    conn, bill = minhash
    old = _old_matches(conn, bill, BASE)
    assert len(old) == 2 + 12 + 2  # the 32s, the 40s, 70 and 126; not the 31s
    sent = Sent(conn)
    new = related.matches(sent.cursor(), bill, BASE, ZZ)
    conn.commit()
    assert new == old
    # The old read sent every bill that shares a band (47 here), each with its signature.
    assert sent.rows("core.bill_minhash") == len(old)


def test_a_bill_lists_the_same_related_bills_as_before(minhash: tuple[Any, str], raw: Any) -> None:
    conn, bill = minhash
    old = _old_matches(conn, bill, BASE)
    related.related_bills(conn, raw, bill, notify=False)
    got = _rows(
        conn,
        "select related_bill_id::text, same_jurisdiction, rank, similarity"
        " from core.related_bills where bill_id = %s order by same_jurisdiction desc, rank",
        (bill,),
    )
    want = []
    for group in (True, False):
        mine = [m for m in old if m[2] is group][: related.TOP]
        want += [(m[0], group, r, m[3]) for r, m in enumerate(mine, start=1)]
    assert [(a, b, c) for a, b, c, _ in got] == [(a, b, c) for a, b, c, _ in want]
    assert all(abs(float(g[3]) - w[3]) < 1e-6 for g, w in zip(got, want, strict=True))


def test_an_unchanged_signature_is_skipped_and_a_recheck_is_not(
    minhash: tuple[Any, str], raw: Any
) -> None:
    conn, bill = minhash
    # The bill's own job (a text publish, the backfill): its signature is the stored one, so
    # nothing it compares changed. It reads no candidate.
    sent = Sent(conn)
    assert related.related_bills(sent, raw, bill) == 0
    assert sent.statements("core.bill_minhash m") == 0
    assert _rows(conn, "select count(*) from core.related_bills") == [(0,)]
    # A match's recheck (notify off) runs: a new signature elsewhere may now list it.
    sent = Sent(conn)
    assert related.related_bills(sent, raw, bill, notify=False) > 0
    assert sent.statements("core.bill_minhash m") == 1


def test_a_recheck_is_not_swallowed_by_the_bills_own_pending_job(db: Any) -> None:
    _state(db, "wa")
    cur = db.cursor()
    bill = str(uuid.uuid4())
    related.queue_related(cur, bill)  # the bill's own job, waiting
    related.queue_related_many(cur, [bill], notify=False)  # a new match asks it to recheck
    db.commit()
    jobs = _rows(
        db,
        "select payload ->> 'notify', dedupe_key from ingest.jobs where kind = %s order by id",
        (related.KIND,),
    )
    assert [n for n, _ in jobs] == ["true", "false"]
    # Each is deduplicated with its own kind of job.
    related.queue_related(cur, bill)
    related.queue_related_many(cur, [bill], notify=False)
    db.commit()
    assert _rows(db, "select count(*) from ingest.jobs where kind = %s", (related.KIND,)) == [(2,)]


def test_the_candidate_read_uses_the_band_index(minhash: tuple[Any, str], admin: Any) -> None:
    admin.cursor().execute("analyze core.bill_minhash")
    plan = _generic_plan(
        admin,
        related.CANDIDATES,
        ["integer[]", "bigint[]", "uuid", "text", "integer", "uuid", "text"],
        "array[1], array[1]::bigint[], gen_random_uuid(), 'v', 5000, gen_random_uuid(), 'x'",
        "enable_seqscan = off",
    )
    assert "bill_minhash_bands" in plan, plan


# --- 3. raise_open ------------------------------------------------------------------------------


def test_raise_reads_only_the_bills_it_raises_in_one_statement(
    two_sessions: Any,  # noqa: F811
    admin: Any,
) -> None:
    conn = two_sessions
    # 30 more current-session bills, with text and no job: nothing to raise.
    [(session,)] = _rows(
        conn,
        "select b.session_id from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.identifier = '2025-2026' limit 1",
    )
    _bills(admin, str(session), ZZ, 5000, 30, 1)
    due = backfill.backlog(conn)
    conn.commit()
    backfill.queue_tiered(conn, [(v, 8) for v, _ in due])
    sent = Sent(conn)
    raised = backfill.raise_open(sent)
    assert raised == len(due) - 1  # the older session's job stays at 8
    # Two current-session bills have jobs to raise: one read, which sends those two. The old
    # one read the sessions, then every bill of each (34 here), one statement a session.
    reads = [n for sql, n in sent.log if "update ingest.jobs" not in sql]
    assert reads == [2], sent.log
    # Run again: nothing left to raise, nothing read.
    sent = Sent(conn)
    assert backfill.raise_open(sent) == 0
    assert sum(n for _, n in sent.log) == 0


# --- 4. bulk.seen -------------------------------------------------------------------------------

FTP = "ftp://ftp.example.test/bills/90R/billtext/pdf"


@pytest.fixture
def markers(db: Any) -> tuple[Any, dict[str, str]]:
    """Two folders of 40 remembered files each, and 10 of another session."""
    known = {f"{FTP}/house_bills/HB00001_HB00099/HB{i:05d}I.pdf": f"m{i}" for i in range(40)}
    known |= {f"{FTP}/senate_bills/SB00001_SB00099/SB{i:05d}I.pdf": f"s{i}" for i in range(40)}
    known |= {
        f"ftp://ftp.example.test/bills/89R/billtext/pdf/house_bills/HB{i:05d}I.pdf": f"o{i}"
        for i in range(10)
    }
    bulk.remember(db, "k706-test", known)
    return db, known


def test_seen_reads_only_the_folders_looked_into(markers: tuple[Any, dict[str, str]]) -> None:
    conn, known = markers
    sent = Sent(conn)
    files = bulk.seen(sent, "k706-test", f"{FTP}/")
    house = f"{FTP}/house_bills/HB00001_HB00099/"
    assert files.get(house + "HB00003I.pdf") == "m3"
    assert files.get(house + "HB00099I.pdf") is None
    assert sent.rows("ingest.bulk_text_files") == 40  # the old read sent all 80
    assert files.get(house + "HB00004I.pdf") == "m4"
    assert sent.statements("ingest.bulk_text_files") == 1  # a folder is read once a run
    # A write is seen by the next read, as the dict it replaces.
    files.update({house + "HB00099I.pdf": "new"})
    assert files.get(house + "HB00099I.pdf") == "new"
    # Read whole, it is the old read's dict, with this run's write.
    want = {k: v for k, v in known.items() if k.startswith(f"{FTP}/")}
    want[house + "HB00099I.pdf"] = "new"
    assert dict(files.items()) == want and len(files) == 81 and bool(files)
    assert files == want
    assert sorted(files) == sorted(want)


def test_seen_with_no_prefix_is_every_marker_of_the_source(
    markers: tuple[Any, dict[str, str]],
) -> None:
    conn, known = markers
    files = bulk.seen(conn, "k706-test", "")
    assert dict(files.items()) == known
    assert bulk.seen(conn, "another-source", "") == {}
    assert not bulk.seen(conn, "another-source", "")


def test_seen_reads_a_folder_through_an_index_range(markers: Any, admin: Any) -> None:
    plan = _generic_plan(
        admin,
        bulk.SEEN_RANGE,
        ["text", "text", "text"],
        "'s', 'ftp://a/', 'ftp://a0'",
        "enable_seqscan = off",
    )
    assert "Index Cond" in plan and "path" in plan.split("Index Cond")[1], plan
