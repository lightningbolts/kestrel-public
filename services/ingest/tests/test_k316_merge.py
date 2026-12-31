"""K-316 (decision 0389): `python -m kestrel_ingest.merge_carryover` on a database seeded with
the two stored copies of carried-over Oklahoma bills, as production holds them.

HB 1816 is stored in "2025" (copy A) and in "2026" (copy B). They share two actions; the third
action, a roll call, and the engrossed version are only on B. Each copy has its own Open States
source id and the events its writes recorded; one of B's duplicate events has an in-app
delivery. Both copies of HB 2000 are on workspace watchlists, so neither can go and the pair
is left for the web app. HB 3021 was introduced in 2026 only and just moves to the term. HB
2100's 2026 copy has a workspace view, which a delete would cascade into, so that copy is the
one kept.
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

from scripts.testing import scratch_db as scratch_dbs

pytestmark = pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k316_merge_test"
OK = JURISDICTIONS["ok"].id


def connect(user: str) -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=SCRATCH, user=user, password=user)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def query(sql: str, *params: Any) -> list[tuple[Any, ...]]:
    conn = connect("kestrel")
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
    def __init__(self, cur: Any) -> None:
        self.cur = cur
        self.run = one(
            cur,
            "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version)"
            " values ('openstates', %s, 'live', 'test') returning id",
            OK,
        )
        self.raw = one(
            cur,
            "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
            " values (%s, 'openstates', 'https://example.test', 1, %s, 'k316') returning id",
            self.run,
            h("raw"),
        )
        self.sessions = {
            year: str(
                one(
                    cur,
                    "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                    " bill_numbering, start_date, end_date) values (%s, %s, %s, 'regular', true,"
                    " %s, %s) returning id",
                    OK,
                    year,
                    f"{year} Regular Session",
                    f"{year}-02-01",
                    f"{year}-05-30",
                )
            )
            for year in ("2025", "2026")
        }

    def bill(self, year: str, number: int, title: str, changed: str, content: str) -> str:
        bill_id = str(
            one(
                self.cur,
                "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id,"
                " bill_type, base_number, identifier, title, stage, introduced_on,"
                " content_hash, changed_at, raw_object_id, last_run_id) values (%s, %s,"
                " 'ok-lower', 'HB', %s, %s, %s, 'introduced', '2025-02-03', %s, %s, %s, %s)"
                " returning id",
                OK,
                self.sessions[year],
                number,
                f"HB {number}",
                title,
                h(content),
                changed,
                self.raw,
                self.run,
            )
        )
        self.cur.execute(
            "insert into core.bill_source_ids (source, source_key, bill_id, content_hash)"
            " values ('openstates', %s, %s, %s)",
            (f"ocd-bill/{year}-{number}", bill_id, h(content)),
        )
        return bill_id

    def action(self, bill_id: str, n: int, on: str, text: str) -> None:
        self.cur.execute(
            "insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, description,"
            " action_hash, raw_object_id) values (%s, %s, %s, 'ok-lower', %s, %s, %s)",
            (bill_id, n, on, text, h(f"{on}|{text}"), self.raw),
        )
        self.event(bill_id, "action.added", f"{on}|{text}", on)

    def version(self, bill_id: str, key: str, n: int) -> None:
        self.cur.execute(
            "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal,"
            " url, raw_object_id) values (%s, %s, %s, %s, %s, %s)",
            (bill_id, key, key.title(), n, f"https://example.test/{key}.pdf", self.raw),
        )

    def vote(self, bill_id: str, year: str, key: str) -> None:
        self.cur.execute(
            "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion,"
            " motion_kind, threshold, record_kind, result, reported_counts, source_key,"
            " raw_object_id) values (%s, 'ok-lower', %s, '2026-03-02', 'THIRD READING',"
            " 'passage', 'majority_elected', 'roll_call', 'pass', '{\"yes\": 70, \"no\": 25}',"
            " %s, %s)",
            (self.sessions[year], bill_id, key, self.raw),
        )
        self.event(bill_id, "vote.recorded", key, "2026-03-02")

    def event(self, bill_id: str, kind: str, key: str, on: str) -> None:
        self.cur.execute(
            "select core.record_event(%s, %s, %s, %s, '{}'::jsonb, %s)",
            (bill_id, kind, key, on, self.run),
        )


@pytest.fixture(scope="module")
def db() -> Iterator[None]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    yield
    scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def seeded(db: None) -> dict[str, str]:
    conn = connect("kestrel")
    try:
        ensure_state(conn, "ok")
        cur = conn.cursor()
        s = Seed(cur)
        ids = {
            "a": s.bill("2025", 1816, "Public finance", "2025-05-01T00:00:00Z", "a"),
            "b": s.bill("2026", 1816, "Public finance", "2026-03-02T00:00:00Z", "b"),
            "watched_a": s.bill("2025", 2000, "Roads", "2025-04-01T00:00:00Z", "wa"),
            "watched_b": s.bill("2026", 2000, "Roads", "2026-04-01T00:00:00Z", "wb"),
            "new": s.bill("2026", 3021, "A 2026 bill", "2026-02-02T00:00:00Z", "n"),
            "viewed_a": s.bill("2025", 2100, "Water", "2025-04-01T00:00:00Z", "va"),
            "viewed_b": s.bill("2026", 2100, "Water", "2026-04-01T00:00:00Z", "vb"),
        }
        for copy in ("a", "b"):
            s.action(ids[copy], 1, "2025-02-03", "First Reading")
            s.action(ids[copy], 2, "2025-02-04", "Second Reading referred to Appropriations")
            s.version(ids[copy], "introduced", 1)
            cur.execute(
                "insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal)"
                " values (%s, 'Smith', 'primary', 1)",
                (ids[copy],),
            )
        s.action(ids["b"], 3, "2026-03-02", "Third Reading, Measure passed")
        s.vote(ids["b"], "2026", "ocd-vote/b-1")
        s.version(ids["b"], "engrossed", 2)
        for copy in ("watched_a", "watched_b", "new", "viewed_a", "viewed_b"):
            s.action(ids[copy], 1, "2025-02-03", "First Reading")
        # A user, a workspace, an in-app delivery of B's copy of the first action's event, and
        # a watchlist item on each copy of HB 2000.
        user = one(
            cur,
            "insert into app.users (auth_user_id, email) values (gen_random_uuid(),"
            " 'k316@example.test') returning id",
        )
        ws = one(
            cur,
            "insert into app.workspaces (slug, name, created_by) values ('k316', 'K316', %s)"
            " returning id",
            user,
        )
        rule = one(
            cur,
            "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel,"
            " cadence) values (%s, %s, '{}', '{action.added}', 'in_app', 'instant') returning id",
            ws,
            user,
        )
        event = one(
            cur,
            "select id from core.event_keys where bill_id = %s and type = 'action.added'"
            " and dedupe_key = '2025-02-03|First Reading'",
            ids["b"],
        )
        cur.execute(
            "insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel)"
            " values (%s, %s, %s, %s, 'in_app')",
            (ws, rule, user, event),
        )
        watchlist = one(
            cur,
            "insert into app.watchlists (workspace_id, name, created_by) values (%s, 'Bills', %s)"
            " returning id",
            ws,
            user,
        )
        for copy in ("watched_a", "watched_b"):
            cur.execute(
                "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by)"
                " values (%s, %s, %s, %s)",
                (ws, watchlist, ids[copy], user),
            )
        # A view of HB 2100's 2026 copy: deleting the copy would cascade into app.bill_views.
        cur.execute(
            "insert into app.bill_views (user_id, workspace_id, bill_id, surface)"
            " values (%s, %s, %s, 'workspace')",
            (user, ws, ids["viewed_b"]),
        )
        conn.commit()
        ids["run"] = str(s.run)
    finally:
        conn.close()
    return ids


def snapshot() -> dict[str, Any]:
    """Row counts the merge must leave as they are, or change as stated."""
    (row,) = query(
        """select (select count(*) from core.bills where jurisdiction_id = %s),
                  (select count(*) from core.bill_events),
                  (select case when to_regclass('app.deliveries') is null then 0
                   else (xpath('/row/c/text()',
                         query_to_xml('select count(*) as c from app.deliveries',
                                      false, true, '')))[1]::text::int end),
                  (select count(*) from core.bill_actions),
                  (select count(*) from core.bill_versions),
                  (select count(*) from core.votes),
                  (select count(*) from core.event_keys),
                  (select count(*) from core.bill_sponsors)""",
        OK,
    )
    return dict(
        zip(
            ("bills", "events", "deliveries", "actions", "versions", "votes", "keys", "sponsors"),
            row,
            strict=True,
        )
    )


def merge(*, dry_run: bool = False) -> tuple[Counter[str], list[Any]]:
    conn = connect("kestrel_normalizer")
    try:
        return merge_state(conn, "ok", dry_run=dry_run)
    finally:
        conn.close()


def where(bill_id: str) -> str | None:
    rows = query(
        "select s.identifier from core.bills b join core.sessions s on s.id = b.session_id"
        " where b.id = %s",
        bill_id,
    )
    return str(rows[0][0]) if rows else None


@pytest.fixture(scope="module")
def merged(seeded: dict[str, str]) -> dict[str, Any]:
    before = snapshot()
    dry, dry_left = merge(dry_run=True)
    after_dry = snapshot()
    counts, left = merge()
    return {
        "before": before,
        "dry": dry,
        "dry_left": dry_left,
        "after_dry": after_dry,
        "counts": counts,
        "left": left,
        "after": snapshot(),
    }


def test_a_dry_run_changes_nothing_and_says_what_a_run_does(merged: dict[str, Any]) -> None:
    assert merged["after_dry"] == merged["before"]
    assert merged["dry"] == merged["counts"]
    assert [g.bill for g in merged["dry_left"]] == [g.bill for g in merged["left"]]


def test_one_bill_holds_the_union_of_both_copies(
    seeded: dict[str, str], merged: dict[str, Any]
) -> None:
    keep = seeded["a"]
    assert where(keep) == "2025-2026"  # the first-year row, moved to the term
    assert where(seeded["b"]) is None
    actions = query(
        "select description from core.bill_actions where bill_id = %s order by acted_on", keep
    )
    assert [a[0] for a in actions] == [
        "First Reading",
        "Second Reading referred to Appropriations",
        "Third Reading, Measure passed",
    ]
    versions = query(
        "select source_version_key from core.bill_versions where bill_id = %s order by 1", keep
    )
    assert versions == [("engrossed",), ("introduced",)]
    votes = query(
        "select v.source_key, s.identifier from core.votes v join core.sessions s"
        " on s.id = v.session_id where v.bill_id = %s",
        keep,
    )
    assert votes == [("ocd-vote/b-1", "2025-2026")]
    keys = query("select source_key from core.bill_source_ids where bill_id = %s order by 1", keep)
    assert keys == [("ocd-bill/2025-1816",), ("ocd-bill/2026-1816",)]
    (sponsors,) = query("select count(*) from core.bill_sponsors where bill_id = %s", keep)
    assert sponsors[0] == 1
    # B changed later and said something else: its hash and changed_at are the kept bill's now.
    (bill,) = query("select content_hash, changed_at::text from core.bills where id = %s", keep)
    assert bytes(bill[0]) == h("b")
    assert bill[1].startswith("2026-03-02")


def test_no_events_and_no_deliveries(seeded: dict[str, str], merged: dict[str, Any]) -> None:
    before, after = merged["before"], merged["after"]
    assert after["deliveries"] == before["deliveries"] == 1
    # The events of B that A already had are gone; none is added.
    assert after["events"] <= before["events"]
    (other_runs,) = query(
        "select count(*) from core.bill_events e join core.bills b on b.id = e.bill_id"
        " where b.jurisdiction_id = %s and e.run_id <> %s",
        OK,
        int(seeded["run"]),
    )
    assert other_runs[0] == 0
    # Each event once on the kept bill; the delivered twin kept, renamed, so its delivery holds.
    keys = query(
        "select type, dedupe_key from core.event_keys where bill_id = %s order by 1, 2",
        seeded["a"],
    )
    assert keys == [
        ("action.added", "2025-02-03|First Reading"),
        ("action.added", f"2025-02-03|First Reading (merged from {seeded['b']})"),
        ("action.added", "2025-02-04|Second Reading referred to Appropriations"),
        ("action.added", "2026-03-02|Third Reading, Measure passed"),
        ("vote.recorded", "ocd-vote/b-1"),
    ]
    assert merged["counts"]["event_keys_renamed"] == 1
    # HB 1816's undelivered twin and HB 2100's twin of its one action.
    assert merged["counts"]["event_keys_dropped"] == 2


def test_copies_app_rows_point_at_are_reported_and_left(
    seeded: dict[str, str], merged: dict[str, Any]
) -> None:
    (watched,) = merged["left"]
    assert watched.bill == "HB 2000"
    assert set(watched.ids) == {seeded["watched_a"], seeded["watched_b"]}
    assert "watchlist_items" in watched.reason  # a foreign key
    assert (where(seeded["watched_a"]), where(seeded["watched_b"])) == ("2025", "2026")
    (items,) = query(
        "select count(*) from app.watchlist_items where bill_id in (%s, %s)",
        seeded["watched_a"],
        seeded["watched_b"],
    )
    assert items[0] == 2


def test_the_copy_app_rows_point_at_is_the_one_kept(
    seeded: dict[str, str], merged: dict[str, Any]
) -> None:
    # Deleting HB 2100's 2026 copy would cascade into app.bill_views, which the normalizer sees
    # only in its table statistics: that copy is kept instead, with its view.
    assert where(seeded["viewed_a"]) is None
    assert where(seeded["viewed_b"]) == "2025-2026"
    (views,) = query("select count(*) from app.bill_views where bill_id = %s", seeded["viewed_b"])
    assert views[0] == 1
    (sources,) = query(
        "select count(*) from core.bill_source_ids where bill_id = %s", seeded["viewed_b"]
    )
    assert sources[0] == 2


def test_a_bill_of_one_year_moves_to_the_term(
    seeded: dict[str, str], merged: dict[str, Any]
) -> None:
    assert where(seeded["new"]) == "2025-2026"
    sessions = dict(
        query(
            "select s.identifier, p.identifier from core.sessions s"
            " left join core.sessions p on p.id = s.parent_id where s.jurisdiction_id = %s",
            OK,
        )
    )
    assert sessions == {"2025": "2025-2026", "2026": "2025-2026", "2025-2026": None}


def test_the_counts(merged: dict[str, Any]) -> None:
    before, after, counts = merged["before"], merged["after"], merged["counts"]
    assert counts["groups"] == 3 and counts["groups_left"] == 1
    assert counts["copies_merged"] == 2
    assert counts["bills_moved_to_term"] == 3
    assert after["bills"] == before["bills"] - 2
    assert after["actions"] == before["actions"] - 3  # each shared action once
    assert after["versions"] == before["versions"] - 1
    assert after["votes"] == before["votes"]
    assert after["sponsors"] == before["sponsors"] - 1


def test_a_second_run_changes_nothing(merged: dict[str, Any]) -> None:
    counts, left = merge()
    assert counts == Counter({"groups_left": 1})
    assert [g.bill for g in left] == ["HB 2000"]
    assert snapshot() == merged["after"]


def test_the_command_prints_counts(
    merged: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = f"postgresql://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{SCRATCH}"
    monkeypatch.setenv("KESTREL_NORMALIZER_DATABASE_URL", url)
    assert main(["--state", "ok", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("dry run, rolled back: ok: {'groups_left': 1}")
    assert "left ok HB 2000" in out


def test_the_open_states_runner_waits_for_the_merge(merged: dict[str, Any]) -> None:
    """The run saves its cursor; until it exists the Open States runner leaves the state alone,
    so a live poll never writes one copy's history onto the other as new (decision 0389)."""
    from kestrel_ingest.openstates.live import waits_for_merge

    conn = connect("kestrel_normalizer")
    try:
        assert not waits_for_merge(conn, JURISDICTIONS["ok"])
        assert waits_for_merge(conn, JURISDICTIONS["hi"])  # not merged here
        assert not waits_for_merge(conn, JURISDICTIONS["tx"])  # no term
    finally:
        conn.rollback()
        conn.close()
