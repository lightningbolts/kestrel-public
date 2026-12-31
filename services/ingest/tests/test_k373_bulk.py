"""K-373 (decision 0443): `merge_carryover` moves the single bills of a term in bulk.

One database is seeded with the carried-over bills of all four term states, as production holds
them: pairs of copies (one with an identical roll call on both copies and a delivered twin
event), a pair both copies of which are on a watchlist (left), a pair whose second copy has a
workspace view (that copy kept), single bills of one year with votes (one of them retired), a
bill and a pair already in the term (Virginia 2026-2027), a Hawaii bill of 2024 (its own term)
and a Hawaii resolution (outside the term). One Virginia single bill has a trigger that writes
to `app.workspaces` when its session changes, so its move is blocked, as a cascade into app
would block it.

The seeded database is copied three times. `old` runs every group on its own path, as K-316
did (`bulk=False`); `new` runs the bulk path; `big` is `new` with 40 more Oklahoma single bills.
Each state is merged with a dry run first and then for real.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.merge_carryover import main, merge_state
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.numbering import ensure_term

from scripts.testing import scratch_db as scratch_dbs

pytestmark = pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SEED = f"{BASE}_k373_seed"
OLD = f"{BASE}_k373_old"
NEW = f"{BASE}_k373_new"
BIG = f"{BASE}_k373_big"
STATES = ("ok", "hi", "nh", "va")
# Each state's terms as (first year, second year), and its other stored years.
TERMS = {
    "ok": [(2025, 2026)],
    "hi": [(2025, 2026)],
    "nh": [(2025, 2026)],
    "va": [(2024, 2025), (2026, 2027)],
}
LONE_YEARS = {"hi": [2024]}
EXTRA = 40


def connect(database: str, user: str = "kestrel") -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def admin(sql: str) -> None:
    conn = connect("postgres")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def copy_db(name: str, template: str) -> None:
    admin(f"drop database if exists {name} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {name} template {template}")
            return
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)


def query(database: str, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    conn = connect(database)
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return [tuple(r) for r in cur.fetchall()] if cur.description else []
    finally:
        conn.commit()
        conn.close()


def one(cur: Any, sql: str, *params: Any) -> Any:
    cur.execute(sql, params)
    return cur.fetchone()[0]


def h(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


class Seed:
    """One state's bills, sessions, actions, votes, and events."""

    def __init__(self, cur: Any, abbr: str) -> None:
        self.cur = cur
        self.abbr = abbr
        self.jid = JURISDICTIONS[abbr].id
        self.chamber = f"{abbr}-lower"
        self.run = one(
            cur,
            "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version)"
            " values ('openstates', %s, 'live', 'test') returning id",
            self.jid,
        )
        self.raw = one(
            cur,
            "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
            " values (%s, 'openstates', 'https://example.test', 1, %s, %s) returning id",
            self.run,
            h(f"raw {abbr}"),
            f"k373-{abbr}",
        )
        years = sorted({y for t in TERMS[abbr] for y in t} | set(LONE_YEARS.get(abbr, [])))
        self.sessions = {
            str(y): str(
                one(
                    cur,
                    "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                    " bill_numbering, start_date, end_date) values (%s, %s, %s, 'regular', true,"
                    " %s, %s) returning id",
                    self.jid,
                    str(y),
                    f"{y} Regular Session",
                    f"{y}-02-01",
                    f"{y}-05-30",
                )
            )
            for y in years
        }

    def term(self, year: int) -> None:
        """The term of `year`, made before the merge (as a fast adapter's poll makes it)."""
        ident = ensure_term(self.cur, self.jid, self.abbr, year)
        self.sessions[ident] = str(
            one(
                self.cur,
                "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
                self.jid,
                ident,
            )
        )

    def bill(
        self, session: str | int, number: int, changed: str, content: str, kind: str = "HB"
    ) -> str:
        session = str(session)
        bill_id = str(
            one(
                self.cur,
                "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id,"
                " bill_type, base_number, identifier, title, stage, introduced_on,"
                " content_hash, changed_at, raw_object_id, last_run_id) values (%s, %s,"
                " %s, %s, %s, %s, %s, 'introduced', '2025-02-03', %s, %s, %s, %s)"
                " returning id",
                self.jid,
                self.sessions[session],
                self.chamber,
                kind,
                number,
                f"{kind} {number}",
                f"Bill {number}",
                h(f"{self.abbr} {content}"),
                changed,
                self.raw,
                self.run,
            )
        )
        self.cur.execute(
            "insert into core.bill_source_ids (source, source_key, bill_id, content_hash)"
            " values ('openstates', %s, %s, %s)",
            (f"ocd-bill/{self.abbr}-{session}-{kind}{number}", bill_id, h(content)),
        )
        return bill_id

    def action(self, bill_id: str, n: int, on: str, text: str) -> None:
        self.cur.execute(
            "insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, description,"
            " action_hash, raw_object_id) values (%s, %s, %s, %s, %s, %s, %s)",
            (bill_id, n, on, self.chamber, text, h(f"{on}|{text}"), self.raw),
        )
        self.event(bill_id, "action.added", f"{on}|{text}", on)

    def version(self, bill_id: str, key: str, n: int) -> None:
        self.cur.execute(
            "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal,"
            " url, raw_object_id) values (%s, %s, %s, %s, %s, %s)",
            (bill_id, key, key.title(), n, f"https://example.test/{key}.pdf", self.raw),
        )

    def vote(self, bill_id: str, session: str | int, key: str, removed: bool = False) -> None:
        self.cur.execute(
            "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion,"
            " motion_kind, threshold, record_kind, result, reported_counts, source_key,"
            " raw_object_id, removed_at) values (%s, %s, %s, '2026-03-02', 'THIRD READING',"
            " 'passage', 'majority_elected', 'roll_call', 'pass', '{\"yes\": 70, \"no\": 25}',"
            " %s, %s, case when %s then now() end)",
            (self.sessions[str(session)], self.chamber, bill_id, key, self.raw, removed),
        )
        self.event(bill_id, "vote.recorded", key, "2026-03-02")

    def event(self, bill_id: str, kind: str, key: str, on: str) -> None:
        self.cur.execute(
            "select core.record_event(%s, %s, %s, %s, '{}'::jsonb, %s)",
            (bill_id, kind, key, on, self.run),
        )

    def singles(self, first: int, years: tuple[int, int], count: int) -> list[str]:
        """`count` bills alone in their group, alternating between the term's two years; the
        first three have a vote, the first a retired one too."""
        ids = []
        for i in range(count):
            year = years[i % 2]
            bill_id = self.bill(year, first + i, f"{2000 + i}-02-02T00:00:00Z", f"s{first + i}")
            self.action(bill_id, 1, f"{year}-02-03", "First Reading")
            if i < 3:
                self.vote(bill_id, year, f"ocd-vote/{self.abbr}-{first + i}")
            if i == 0:
                self.vote(bill_id, year, f"ocd-vote/{self.abbr}-{first + i}-old", removed=True)
            ids.append(bill_id)
        return ids


class App:
    """A user, a workspace, an in-app alert rule, and a watchlist, shared by every state."""

    def __init__(self, cur: Any) -> None:
        self.cur = cur
        self.user = one(
            cur,
            "insert into app.users (auth_user_id, email) values (gen_random_uuid(),"
            " 'k373@example.test') returning id",
        )
        self.ws = one(
            cur,
            "insert into app.workspaces (slug, name, created_by) values ('k373', 'K373', %s)"
            " returning id",
            self.user,
        )
        self.rule = one(
            cur,
            "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel,"
            " cadence) values (%s, %s, '{}', '{action.added}', 'in_app', 'instant') returning id",
            self.ws,
            self.user,
        )
        self.watchlist = one(
            cur,
            "insert into app.watchlists (workspace_id, name, created_by) values (%s, 'Bills', %s)"
            " returning id",
            self.ws,
            self.user,
        )

    def deliver(self, bill_id: str, dedupe_key: str) -> None:
        event = one(
            self.cur,
            "select id from core.event_keys where bill_id = %s and type = 'action.added'"
            " and dedupe_key = %s",
            bill_id,
            dedupe_key,
        )
        self.cur.execute(
            "insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel)"
            " values (%s, %s, %s, %s, 'in_app')",
            (self.ws, self.rule, self.user, event),
        )

    def watch(self, bill_id: str) -> None:
        self.cur.execute(
            "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by)"
            " values (%s, %s, %s, %s)",
            (self.ws, self.watchlist, bill_id, self.user),
        )

    def view(self, bill_id: str) -> None:
        self.cur.execute(
            "insert into app.bill_views (user_id, workspace_id, bill_id, surface)"
            " values (%s, %s, %s, 'workspace')",
            (self.user, self.ws, bill_id),
        )


def seed_state(cur: Any, app: App, abbr: str) -> dict[str, str]:
    s = Seed(cur, abbr)
    ids: dict[str, str] = {}
    if abbr == "va":
        s.term(2026)  # 2026-2027 exists, with 2026 under it
    for t, (y1, y2) in enumerate(TERMS[abbr]):
        # A pair: the shared actions once, B's roll call and version moved, the identical roll
        # call on both copies kept once, the delivered twin event renamed.
        a = s.bill(y1, 100 + t, f"{y1}-05-01T00:00:00Z", f"a{t}")
        b = s.bill(y2, 100 + t, f"{y2}-03-02T00:00:00Z", f"b{t}")
        for copy in (a, b):
            s.action(copy, 1, f"{y1}-02-03", "First Reading")
            s.action(copy, 2, f"{y1}-02-04", "Second Reading")
            s.version(copy, "introduced", 1)
            s.vote(copy, y1 if copy == a else y2, f"ocd-vote/{abbr}-{copy}")
            cur.execute(
                "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal)"
                " values (%s, 'Smith', 'primary', 1)",
                (copy,),
            )
        s.action(b, 3, f"{y2}-03-02", "Third Reading, Measure passed")
        s.version(b, "engrossed", 2)
        app.deliver(b, f"{y1}-02-03|First Reading")
        ids[f"pair{t}"] = a
        ids.update(
            {f"single{t}_{i}": x for i, x in enumerate(s.singles(1000 + 100 * t, (y1, y2), 5))}
        )
        if t == 0:
            # Both copies watched: left. The second copy viewed: that copy kept.
            for key, number in (("watched", 200), ("viewed", 300)):
                ids[f"{key}_a"] = s.bill(y1, number, f"{y1}-04-01T00:00:00Z", f"{key}a")
                ids[f"{key}_b"] = s.bill(y2, number, f"{y2}-04-01T00:00:00Z", f"{key}b")
                for copy in (ids[f"{key}_a"], ids[f"{key}_b"]):
                    s.action(copy, 1, f"{y1}-02-03", "First Reading")
            app.watch(ids["watched_a"])
            app.watch(ids["watched_b"])
            app.view(ids["viewed_b"])
    if abbr == "va":
        # Already in the term: a bill alone (not a group) and a pair kept on its term copy.
        ids["in_term"] = s.bill("2026-2027", 5000, "2026-02-02T00:00:00Z", "t")
        ids["term_copy"] = s.bill("2026-2027", 110, "2026-02-02T00:00:00Z", "tc")
        ids["year_copy"] = s.bill(2027, 110, "2027-02-02T00:00:00Z", "yc")
        s.action(ids["year_copy"], 1, "2027-02-03", "First Reading")
        # A move that writes an app row (as a cascade into app would): blocked, and left.
        blocked = ids["blocked"] = ids["single0_2"]
        cur.execute(
            "create function core.k373_touch_app() returns trigger language plpgsql"
            " security definer as $$ begin"
            " update app.workspaces set name = name where slug = 'k373'; return new;"
            " end $$"
        )
        cur.execute(
            "create trigger k373_touch_app after update of session_id on core.bills"
            f" for each row when (old.id = '{blocked}'::uuid"
            " and new.session_id is distinct from old.session_id)"
            " execute function core.k373_touch_app()"
        )
    if abbr == "hi":
        # 2024 is in the 2023-2024 term: a bill alone there moves to it. A resolution of 2025
        # is outside the term's types and stays.
        ids["hi_2024"] = s.bill(2024, 100, "2024-03-01T00:00:00Z", "h24")
        ids["resolution"] = s.bill(2025, 1, "2025-03-01T00:00:00Z", "hr", kind="HR")
    return ids


@pytest.fixture(scope="module")
def seeded() -> Iterator[dict[str, dict[str, str]]]:
    copy_db(SEED, BASE)
    conn = connect(SEED)
    try:
        cur = conn.cursor()
        app = App(cur)
        ids = {}
        for abbr in STATES:
            ensure_state(conn, abbr)
            ids[abbr] = seed_state(cur, app, abbr)
        conn.commit()
    finally:
        conn.close()
    for name in (OLD, NEW, BIG):
        copy_db(name, SEED)
    conn = connect(BIG)
    try:
        s = Seed.__new__(Seed)
        cur = conn.cursor()
        s.cur, s.abbr, s.jid, s.chamber = cur, "ok", JURISDICTIONS["ok"].id, "ok-lower"
        s.run = one(cur, "select max(id) from ingest.runs where jurisdiction_id = %s", s.jid)
        s.raw = one(cur, "select max(id) from ingest.raw_objects where run_id = %s", s.run)
        s.sessions = {
            str(r[0]): str(r[1])
            for r in query(
                BIG, "select identifier, id from core.sessions where jurisdiction_id = %s", s.jid
            )
        }
        s.singles(3000, (2025, 2026), EXTRA)
        conn.commit()
    finally:
        conn.close()
    yield ids
    for name in (SEED, OLD, NEW, BIG):
        scratch_dbs.release(name)


class Counted:
    """A connection whose cursors count the statements they run."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.statements = 0

    def cursor(self) -> Any:
        return _CountedCursor(self, self._conn.cursor())

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _CountedCursor:
    def __init__(self, owner: Counted, cur: Any) -> None:
        self._owner = owner
        self._cur = cur

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        self._owner.statements += 1
        return self._cur.execute(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cur, name)


def run(database: str, abbr: str, *, dry_run: bool, bulk: bool) -> dict[str, Any]:
    conn = Counted(connect(database, "kestrel_normalizer"))
    try:
        counts, left = merge_state(conn, abbr, dry_run=dry_run, bulk=bulk)
    finally:
        conn.close()
    return {
        "counts": counts,
        "left": [(g.state, g.bill, sorted(g.ids), g.reason) for g in left],
        "statements": conn.statements,
    }


def rows(database: str) -> dict[str, Any]:
    """Every row the merge may change, by id, with sessions by identifier."""
    q = {
        "bills": "select b.id::text, s.identifier, encode(b.content_hash, 'hex'),"
        " b.changed_at::text, b.introduced_on::text from core.bills b"
        " join core.sessions s on s.id = b.session_id",
        "sessions": "select s.jurisdiction_id, s.identifier, p.identifier from core.sessions s"
        " left join core.sessions p on p.id = s.parent_id",
        "votes": "select v.id::text, v.bill_id::text, s.identifier, v.removed_at is null,"
        " v.replaced_by::text from core.votes v join core.sessions s on s.id = v.session_id",
        "actions": "select id::text, bill_id::text from core.bill_actions",
        "versions": "select id::text, bill_id::text from core.bill_versions",
        "sponsors": "select bill_id::text, kind, name_raw from core.bill_sponsors",
        "source_ids": "select source_key, bill_id::text from core.bill_source_ids",
        "event_keys": "select id::text, bill_id::text, type, dedupe_key from core.event_keys",
        "events": "select event_id::text, bill_id::text, run_id from core.bill_events",
        "event_runs": "select event_id::text, run_id from core.bill_events",
        "deliveries": "select id::text, event_id::text from app.deliveries",
        "watchlist_items": "select id::text, bill_id::text from app.watchlist_items",
        "bill_views": "select bill_id::text from app.bill_views",
        "workspaces": "select id::text, name from app.workspaces",
    }
    return {name: sorted(map(repr, query(database, sql))) for name, sql in q.items()}


@pytest.fixture(scope="module")
def merged(seeded: dict[str, dict[str, str]]) -> dict[Any, Any]:
    before = rows(OLD)
    out: dict[Any, Any] = {"before": before}
    for database, bulk in ((OLD, False), (NEW, True), (BIG, True)):
        for abbr in STATES:
            out[(database, abbr, "dry")] = run(database, abbr, dry_run=True, bulk=bulk)
        out[(database, "after_dry")] = rows(database)
        for abbr in STATES:
            out[(database, abbr, "real")] = run(database, abbr, dry_run=False, bulk=bulk)
        out[database] = rows(database)
    return out


@pytest.mark.parametrize("abbr", STATES)
def test_the_counts_and_left_groups_equal_the_per_group_path(
    merged: dict[Any, Any], abbr: str
) -> None:
    for kind in ("dry", "real"):
        old, new = merged[(OLD, abbr, kind)], merged[(NEW, abbr, kind)]
        assert new["counts"] == old["counts"]
        assert new["left"] == old["left"]


def test_the_resulting_rows_equal_the_per_group_path(merged: dict[Any, Any]) -> None:
    for table, old in merged[OLD].items():
        assert merged[NEW][table] == old, table
    assert merged[NEW] != merged["before"]


@pytest.mark.parametrize("abbr", STATES)
def test_a_dry_run_says_what_the_real_run_does(merged: dict[Any, Any], abbr: str) -> None:
    for database in (OLD, NEW, BIG):
        dry, real = merged[(database, abbr, "dry")], merged[(database, abbr, "real")]
        assert dry["counts"] == real["counts"]
        assert dry["left"] == real["left"]


def test_a_dry_run_changes_nothing(merged: dict[Any, Any]) -> None:
    for database in (OLD, NEW):
        assert merged[(database, "after_dry")] == merged["before"]


def test_the_counts(seeded: dict[str, dict[str, str]], merged: dict[Any, Any]) -> None:
    ok = merged[(NEW, "ok", "real")]["counts"]
    # One pair and one viewed pair merged; the watched pair left. Five singles and the two
    # kept pair bills moved.
    assert ok["groups"] == 7 and ok["groups_left"] == 1
    assert ok["copies_merged"] == 2
    assert ok["bills_moved_to_term"] == 7
    assert ok["votes_retired"] == 1
    # The pair's two votes and the singles' four (one of them retired before).
    assert ok["votes_moved"] == 6
    va = merged[(NEW, "va", "real")]
    # Two terms: two pairs, the viewed pair and the pair kept on its term copy; ten singles,
    # one of them blocked.
    assert va["counts"]["groups"] == 13 and va["counts"]["groups_left"] == 2
    assert va["counts"]["bills_moved_to_term"] == 12
    assert [(g[1], g[3]) for g in va["left"]] == [
        ("HB 200", va["left"][0][3]),
        ("HB 1002", "would change workspaces"),
    ]
    assert "watchlist_items" in va["left"][0][3]
    assert va["left"][1][2] == [seeded["va"]["blocked"]]
    hi = merged[(NEW, "hi", "real")]["counts"]
    assert hi["bills_moved_to_term"] == 8  # the 2024 bill to 2023-2024 too


def test_where_the_bills_are(seeded: dict[str, dict[str, str]], merged: dict[Any, Any]) -> None:
    def where(bill_id: str) -> str | None:
        found = query(
            NEW,
            "select s.identifier from core.bills b join core.sessions s on s.id = b.session_id"
            " where b.id = %s",
            bill_id,
        )
        return str(found[0][0]) if found else None

    ok, va, hi = seeded["ok"], seeded["va"], seeded["hi"]
    assert where(ok["single0_0"]) == where(ok["single0_1"]) == "2025-2026"
    assert where(va["single1_0"]) == "2026-2027"
    assert where(va["blocked"]) == "2024"
    assert where(va["in_term"]) == where(va["term_copy"]) == "2026-2027"
    assert where(va["year_copy"]) is None
    assert where(hi["hi_2024"]) == "2023-2024"
    assert where(hi["resolution"]) == "2025"
    votes = query(
        NEW,
        "select s.identifier from core.votes v join core.sessions s on s.id = v.session_id"
        " where v.bill_id = %s",
        ok["single0_0"],
    )
    assert sorted(votes) == [("2025-2026",), ("2025-2026",)]


def test_no_events_no_deliveries_and_no_app_rows(merged: dict[Any, Any]) -> None:
    before, after = merged["before"], merged[NEW]
    assert after["deliveries"] == before["deliveries"]
    # Events move with their bill; none is added, and none comes from another run.
    assert set(after["event_runs"]) <= set(before["event_runs"])
    for table in ("watchlist_items", "bill_views", "workspaces"):
        assert after[table] == before[table], table


def test_single_bills_cost_a_fixed_number_of_statements(merged: dict[Any, Any]) -> None:
    """40 more single bills in one term: the same statements, not 40 groups' worth."""
    for kind in ("dry", "real"):
        new, big = merged[(NEW, "ok", kind)], merged[(BIG, "ok", kind)]
        assert big["counts"]["bills_moved_to_term"] == new["counts"]["bills_moved_to_term"] + EXTRA
        assert big["statements"] == new["statements"], kind
    # The per-group path pays for every bill.
    old = merged[(OLD, "ok", "real")]["statements"]
    assert old > merged[(NEW, "ok", "real")]["statements"]


def test_a_second_run_changes_nothing(merged: dict[Any, Any]) -> None:
    for abbr in STATES:
        again = run(NEW, abbr, dry_run=False, bulk=True)
        assert again["counts"] == Counter({"groups_left": len(merged[(NEW, abbr, "real")]["left"])})
    assert rows(NEW) == merged[NEW]


def test_the_command_shows_progress_per_term(
    merged: dict[Any, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = f"postgresql://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{BIG}"
    monkeypatch.setenv("KESTREL_NORMALIZER_DATABASE_URL", url)
    assert main(["--state", "va", "--dry-run"]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("dry run, rolled back: va: {'groups_left': 2}")
    assert "va 2024-2025:" in captured.err and "va 2026-2027:" in captured.err
    assert "left" in captured.err


@pytest.mark.parametrize("abbr", STATES)
def test_a_dry_run_that_makes_the_terms_again_says_the_same(
    merged: dict[Any, Any], abbr: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A long dry run lets go of the year rows and makes the terms again: same counts."""
    from kestrel_ingest import merge_carryover

    monkeypatch.setattr(merge_carryover, "DRY_RUN_HOLD", -1.0)  # before every piece of work
    dry = run(SEED, abbr, dry_run=True, bulk=True)  # the seed is still unmerged
    real = merged[(NEW, abbr, "real")]
    assert (dry["counts"], dry["left"]) == (real["counts"], real["left"])
    assert dry["statements"] > merged[(NEW, abbr, "dry")]["statements"]
