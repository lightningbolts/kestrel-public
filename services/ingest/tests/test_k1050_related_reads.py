"""K-1050: the related-bills candidate read sends only the rows the job reads.

The read sent every qualifying candidate (142 million rows in 1.0 million calls since
9 December), and `related_bills` read only the first TOP of each group and the first MAX_NOTIFY
overall. The new read ranks in the database by the same total order and sends only those rows.

Each test runs the old read (copied verbatim below) and the new one on the same data, in one
transaction on the migrated database (KESTREL_DB_NAME) that is rolled back, and checks that the
job reads exactly the same rows: the same related bills, scores, ranks and order, the same
recheck targets, and the same rows written by `related_bills`.
"""

from __future__ import annotations

import os
import random
from collections.abc import Iterator, Sequence
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.text import backfill, related
from kestrel_ingest.text.related import (
    MAX_CANDIDATES,
    MAX_NOTIFY,
    MIN_CONTAINMENT,
    MIN_CONTAINMENT_SHINGLES,
    MIN_EMBEDDED_SAME,
    MIN_SAME,
    MINHASH_VERSION,
    SIGNATURE_SIZE,
    TOP,
    bands,
)

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")

# --- the old read, verbatim (related.py before K-1050) ----------------------------------------

OLD_CANDIDATES = f"""
with candidates as materialized (
    select m.bill_id, m.version_id, m.shingles,
           (select count(*)::int from unnest(m.signature, %s::integer[]) x(a, o)
             where x.a = x.o) as same
      from core.bill_minhash m
     where m.bands && %s::bigint[] and m.bill_id <> %s and m.minhash_version = %s
     limit %s
), scores as (
    select c.*, least(1.0, c.same::float8 * (c.shingles + target.shingles)
           / (({SIGNATURE_SIZE} + c.same) * least(c.shingles, target.shingles))) as containment
      from candidates c
      cross join (select shingles from core.bill_minhash where bill_id = %s) target
     where c.same >= {MIN_SAME}
        or (c.same >= {MIN_EMBEDDED_SAME}
            and least(c.shingles, target.shingles) >= {MIN_CONTAINMENT_SHINGLES})
), qualified as (
    select s.*, b.jurisdiction_id = %s as home
      from scores s join core.bills b on b.id = s.bill_id
     where s.same >= {MIN_SAME} or s.containment >= {MIN_CONTAINMENT}
)
select bill_id, version_id, same, home from qualified
 where same >= {MIN_SAME} or not home
 order by greatest(same::float8 / {SIGNATURE_SIZE},
                   case when not home then containment / 2 end) desc,
          same desc, bill_id
"""


def old_matches(
    cur: Any, bill_id: str, sig: Sequence[int], jurisdiction: str
) -> list[tuple[str, str, bool, float]]:
    """Best first in each group. Store Jaccard even when containment promoted the pair."""
    cur.execute(
        OLD_CANDIDATES,
        (list(sig), bands(sig), bill_id, MINHASH_VERSION, MAX_CANDIDATES, bill_id, jurisdiction),
    )
    return [
        (str(other), str(version), bool(home), int(same) / SIGNATURE_SIZE)
        for other, version, same, home in cur.fetchall()
    ]


# --- what related_bills reads from the matches (related.py, related_bills) --------------------


def used(found: list[tuple[str, str, bool, float]]) -> tuple[Any, ...]:
    want: dict[str, tuple[bool, int, float, str]] = {}
    for group in (True, False):
        for rank, (other, other_version, _, score) in enumerate(
            [m for m in found if m[2] is group][:TOP], start=1
        ):
            want[other] = (group, rank, score, other_version)
    targets = list(dict.fromkeys([*want, *(m[0] for m in found[:MAX_NOTIFY])]))[:MAX_NOTIFY]
    return list(want.items()), targets, bool(found)


# --- one rolled-back transaction ---------------------------------------------------------------


class _NoCommit:
    """The normalizer connection, with commit held back so the test's transaction stays open."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn

    def cursor(self) -> Any:
        return self.conn.cursor()

    def commit(self) -> None:
        pass


@pytest.fixture
def db() -> Iterator[Any]:
    conn = pg8000.dbapi.connect(
        host=HOST, database=DB, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        for code in ("wa", "or"):
            ensure_state(conn, code)
        yield conn
    finally:
        conn.rollback()
        conn.close()


class World:
    def __init__(self, conn: Any, seed: int) -> None:
        self.conn = conn
        self.cur = conn.cursor()
        self.rng = random.Random(seed)
        self.label = f"k1050-{seed}"
        self.home = backfill.jurisdiction_id("wa")
        self.away = backfill.jurisdiction_id("or")
        self.sessions = {j: self._session(j) for j in (self.home, self.away)}
        self.number = 0
        # A random target signature: its bands are shared with no row outside this test.
        self.sig = [self.rng.randrange(-(1 << 31), 1 << 31) for _ in range(SIGNATURE_SIZE)]
        self.key = bands(self.sig)[self.rng.randrange(len(self.sig) // 2)]

    def _session(self, jurisdiction: str) -> str:
        self.cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, %s, %s, 'regular', true) returning id",
            (jurisdiction, self.label, self.label),
        )
        return str(self.cur.fetchone()[0])

    def bill(self, jurisdiction: str, sig: list[int], shingles: int, band: list[int]) -> str:
        self.number += 1
        self.cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'SB', %s, %s, 'A bill', 'introduced', '\\x00', now()) returning id",
            (jurisdiction, self.sessions[jurisdiction], self.number, f"SB {self.number}"),
        )
        bill = str(self.cur.fetchone()[0])
        self.cur.execute(
            "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal,"
            " url, text_sha256, text_object_key) values (%s, 'v1', 'V1', 1, %s, '\\x01', 'k')"
            " returning id",
            (bill, f"https://example.test/{self.number}"),
        )
        version = str(self.cur.fetchone()[0])
        self.cur.execute(
            "insert into core.bill_minhash (bill_id, version_id, minhash_version, shingles,"
            " signature, bands) values (%s, %s, %s, %s, %s::integer[], %s::bigint[])",
            (bill, version, MINHASH_VERSION, shingles, sig, band),
        )
        return bill

    def target(self, shingles: int = 500) -> str:
        return self.bill(self.home, self.sig, shingles, bands(self.sig))

    def candidate(self, home: bool, same: int, shingles: int) -> str:
        """A bill whose signature equals the target's in `same` places and shares one band."""
        places = set(self.rng.sample(range(SIGNATURE_SIZE), same))
        sig = [v if i in places else v ^ 0x5A5A5A5A for i, v in enumerate(self.sig)]
        return self.bill(self.home if home else self.away, sig, shingles, [self.key])


def check(world: World, bill: str) -> list[tuple[str, str, bool, float]]:
    old = old_matches(world.cur, bill, world.sig, world.home)
    new = related.matches(world.cur, bill, world.sig, world.home)
    assert used(new) == used(old)
    # The new rows are the old list's first TOP of each group and first MAX_NOTIFY, in order.
    keep = {m[0] for m in old[:MAX_NOTIFY]}
    for group in (True, False):
        keep |= {m[0] for m in [m for m in old if m[2] is group][:TOP]}
    assert new == [m for m in old if m[0] in keep]
    assert len(new) <= MAX_NOTIFY + TOP
    return old


def old_refresh(
    cur: Any, bill_id: str, version_id: str, sig: Sequence[int], jurisdiction: str
) -> int:
    """A recheck as it was before K-1132: both lists compared here, row by row (verbatim)."""
    changed = 0
    want: dict[str, tuple[bool, int, float, str]] = {}
    found_matches = old_matches(cur, bill_id, sig, jurisdiction)
    for group in (True, False):
        for rank, (other, other_version, _, score) in enumerate(
            [m for m in found_matches if m[2] is group][:TOP], start=1
        ):
            want[other] = (group, rank, score, other_version)
    cur.execute(
        "select related_bill_id, same_jurisdiction, rank, similarity, version_id,"
        " related_version_id, method from core.related_bills where bill_id = %s",
        (bill_id,),
    )
    have = {str(r[0]): r for r in cur.fetchall()}
    for other in sorted(set(have) - set(want)):
        cur.execute(
            "delete from core.related_bills where bill_id = %s and related_bill_id = %s",
            (bill_id, other),
        )
        changed += 1
    for other, (same, rank, score, other_version) in want.items():
        old = have.get(other)
        if (
            old is not None
            and old[1] == same
            and old[2] == rank
            and abs(float(old[3]) - score) < 1e-6
            and str(old[4]) == version_id
            and str(old[5]) == other_version
            and old[6] == MINHASH_VERSION
        ):
            continue
        cur.execute(
            "insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank,"
            " similarity, version_id, related_version_id, method)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (bill_id, related_bill_id) do update set"
            " same_jurisdiction = excluded.same_jurisdiction, rank = excluded.rank,"
            " similarity = excluded.similarity, version_id = excluded.version_id,"
            " related_version_id = excluded.related_version_id, method = excluded.method,"
            " computed_at = now()",
            (bill_id, other, same, rank, score, version_id, other_version, MINHASH_VERSION),
        )
        changed += 1
    return changed


def write_both(world: World, bill: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """related_bills writes the same rows with the old read as with the new one."""
    conn = _NoCommit(world.conn)

    def written() -> list[tuple[Any, ...]]:
        world.cur.execute(
            "select related_bill_id::text, same_jurisdiction, rank, similarity,"
            " version_id::text, related_version_id::text, method from core.related_bills"
            " where bill_id = %s order by 2, 3",
            (bill,),
        )
        return [tuple(r) for r in world.cur.fetchall()]

    # Stored rows to compare with: none, then this list with one row wrong, one stale and one gone.
    write_once(world, bill, conn, written, monkeypatch)
    related.related_bills(conn, None, bill, notify=False)  # type: ignore[arg-type]
    assert related.related_bills(conn, None, bill, notify=False) == 0  # type: ignore[arg-type]
    rows = written()
    if len(rows) >= 3:
        world.cur.execute(
            "update core.related_bills set similarity = 0.01 where bill_id = %s"
            " and related_bill_id = %s",
            (bill, rows[0][0]),
        )
        world.cur.execute(
            "delete from core.related_bills where bill_id = %s and related_bill_id = %s",
            (bill, rows[1][0]),
        )
    stale = world.candidate(True, 1, 50)
    world.cur.execute(
        "insert into core.related_bills select %s, %s, true, 9, 0.3, version_id, version_id, 'old'"
        " from core.bill_minhash where bill_id = %s",
        (bill, stale, stale),
    )
    write_once(world, bill, conn, written, monkeypatch)


def write_once(
    world: World, bill: str, conn: Any, written: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.cur.execute("savepoint k1050")
    changed_new = related.related_bills(conn, None, bill, notify=False)  # type: ignore[arg-type]
    rows_new = written()
    world.cur.execute("rollback to savepoint k1050")
    with monkeypatch.context() as patch:
        patch.setattr(related, "refresh", old_refresh)
        changed_old = related.related_bills(conn, None, bill, notify=False)  # type: ignore[arg-type]
    rows_old = written()
    world.cur.execute("rollback to savepoint k1050")
    assert (changed_new, rows_new) == (changed_old, rows_old)


# --- the cases ---------------------------------------------------------------------------------


def test_no_candidates(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(db, 1)
    bill = world.target()
    world.candidate(True, MIN_SAME - 1, 50)  # shares a band but does not qualify
    assert check(world, bill) == []
    write_both(world, bill, monkeypatch)


def test_fewer_than_top(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(db, 2)
    bill = world.target()
    for same in (40, 70, 33):
        world.candidate(True, same, 400)
    world.candidate(False, 35, 400)
    world.candidate(False, MIN_EMBEDDED_SAME, 100)  # qualifies only by containment
    old = check(world, bill)
    assert len(old) == 5
    write_both(world, bill, monkeypatch)


def test_equal_scores_break_by_bill_id(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(db, 3)
    bill = world.target()
    for _ in range(70):
        world.candidate(True, 40, 400)
    for _ in range(25):
        world.candidate(False, 40, 400)
    old = check(world, bill)
    assert len(old) == 95
    write_both(world, bill, monkeypatch)


def test_home_fills_the_first_fifty(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The other group's best ten still come back when every one of the first fifty is home."""
    world = World(db, 4)
    bill = world.target()
    for i in range(80):
        world.candidate(True, 90 + i % 30, 400)
    for i in range(15):
        world.candidate(False, MIN_SAME + i % 3, 400)
    old = check(world, bill)
    assert all(m[2] for m in old[:MAX_NOTIFY])
    write_both(world, bill, monkeypatch)


def test_away_fills_the_first_fifty(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(db, 5)
    bill = world.target()
    for i in range(70):
        world.candidate(False, 100 + i % 20, 400)
    for i in range(14):
        world.candidate(True, MIN_SAME + i % 4, 400)
    old = check(world, bill)
    assert not any(m[2] for m in old[:MAX_NOTIFY])
    write_both(world, bill, monkeypatch)


def test_mixed_with_containment_and_ties(db: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Containment-promoted cross-state matches, ties between a Jaccard score and half a
    containment score, and many equal scores, over many shapes."""
    for seed in range(6, 12):
        world = World(db, seed)
        bill = world.target(world.rng.choice([150, 500, 2000]))
        for _ in range(world.rng.randrange(60, 160)):
            home = world.rng.random() < 0.5
            same = world.rng.choice(
                [MIN_EMBEDDED_SAME, MIN_EMBEDDED_SAME + 1, 25, 31, MIN_SAME, 40, 40, 63, 90, 126]
            )
            shingles = world.rng.choice([99, 100, 150, 400, 500, 3000, 20000])
            world.candidate(home, same, shingles)
        check(world, bill)
        write_both(world, bill, monkeypatch)
        monkeypatch.undo()
