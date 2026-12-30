"""K-959, second pass: the rollup opens only the place that changed (decision 0861). With the
federal side, Washington and two more states, a scoped refresh after each kind of change leaves
exactly the rows a rollup from nothing gives, and touches no other place."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import US, ensure_state
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import rollups
from test_k07_live_db import HOST
from test_k939_lobby_rollups import Q2, client, conn, filing, l2, one, org, rows, seeded  # noqa: F401
from test_k957_lobby_rollup import assert_matches_oracle
from test_k957_oracle import ORDER, read
from test_k957_synthetic import SMALL, org_id, seed
from test_k959_legacy import store_legacy

OR = "ocd-jurisdiction/country:us/state:or/government"
TX = "ocd-jurisdiction/country:us/state:tx/government"

STATE_ROWS = """
insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,
  period_start, period_end, compensation, compensation_low, compensation_high, expenses, subjects,
  source_key, filer_key, source_url, content_hash)
select '{j}', (select o.id from core.orgs o where o.id =
         ('0195e000-0000-7000-8000-' || lpad(((n * 7) % 240 + 1)::text, 12, '0'))::uuid),
       'Client ' || n, '{abbr} lobbyist ' || (n % 30), make_date(2023 + n % 4, n % 12 + 1, 1),
       make_date(2023 + n % 4, n % 12 + 1, 28),
       {pay}, case when n % 5 = 0 then array['Timber', 'Water'] else array['Water'] end,
       '{abbr}:' || n, '{abbr}-' || (n % 30), 'https://{abbr}.example/' || n, 'x'
from generate_series(1, 900) n
"""
LINK = """
insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
select r.org_id, b.id, r.period_start, 'report',
       jsonb_build_object('reports', jsonb_agg(jsonb_build_object('source_key', r.source_key)))
from core.lobby_reports r cross join core.bills b
where r.jurisdiction_id = '{j}' and b.jurisdiction_id = '{j}' and r.org_id is not null and {which}
group by 1, 2, 3
"""


def add_bills(db: Any, j: str, n: int) -> None:
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025', '2025', 'regular', true) returning id",
        (j,),
    )
    session = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) select %s, %s::uuid, 'HB', n, 'HB ' || n, 'A',"
        " 'introduced', 'x', now() from generate_series(1, %s) n",
        (j, str(session), n),
    )
    db.commit()


def add_state(db: Any, abbr: str, j: str, pay: str) -> None:
    ensure_state(db, abbr)
    db.commit()
    add_bills(db, j, 5)
    one(db, STATE_ROWS.format(j=j, abbr=abbr, pay=pay))
    one(db, LINK.format(j=j, which="r.source_key like '%1' and b.base_number < 4"))
    rollups.register(db, j, f"{abbr}-lobby")


# Exact pay in one state; ranges, a few exact amounts and missing ones in the other.
EXACT = "100 + n, null, null, case when n % 3 = 0 then 10 end"
RANGES = (
    "case when n % 50 = 0 then 5000 end, case when n % 4 <> 0 then n * 10 end,"
    " case when n % 4 <> 0 and n % 9 <> 0 then n * 20 end, null"
)


@pytest.fixture
def four(conn: Any, seeded: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:  # noqa: F811
    monkeypatch.setattr(rollups, "BATCH", 200)
    seed(conn, SMALL)
    add_state(conn, "or", OR, EXACT)
    add_state(conn, "tx", TX, RANGES)
    # One lobbyist's name written two ways in one month: the choice must not depend on row order.
    one(
        conn,
        "update core.lobby_reports set lobbyist_name = lobbyist_name || '.'"
        " where filer_key like 'or-%' and right(source_key, 1) in ('3', '6', '9')",
    )
    # Two organizations with more filings than a summary keeps, so one place hides another's.
    for n in range(10):
        client(conn, 7000 + n, 3, f"Busy {n}", org_id(301))
        for year in range(2015, 2022):
            filing(conn, 3, 7000 + n, Q2.replace(year=year), income="100",
                   posted=f"{year}-07-15", ftype="Q2")  # fmt: skip
    one(
        conn,
        "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,"
        " period_start, period_end, compensation, source_key, filer_key, source_url, content_hash)"
        " select %s, %s::uuid, 'Busy', 'Busy lobbyist ' || n, '2026-05-01', '2026-05-31', n,"
        "  'or:busy:' || n, 'or-busy-' || n, 'https://or.example/busy/' || n, 'x'"
        " from generate_series(1, 8) n",
        OR,
        org_id(301),
    )
    one(
        conn,
        "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,"
        " period_start, period_end, compensation, source_key, filer_key, source_url, content_hash)"
        " select %s, %s::uuid, 'Busy', 'Old lobbyist ' || n, '2016-05-01', '2016-05-31', n,"
        "  'or:old:' || n, 'or-old-' || n, 'https://or.example/old/' || n, 'x'"
        " from generate_series(1, 70) n",
        OR,
        org_id(302),
    )
    client(conn, 7100, 3, "Busy too", org_id(302))
    filing(conn, 3, 7100, Q2, income="100", posted="2025-07-15", ftype="Q2")
    return seeded


def from_nothing(db: Any) -> dict[str, list[tuple[Any, ...]]]:
    """Every rollup table's rows after a rollup that finds none of its own rows or digests."""
    cur = db.cursor()
    for table in [*ORDER, "lobby_rollup_digests"]:
        cur.execute(f"delete from core.{table}")
    cur.execute(
        "update ingest.cursors set cursor = cursor - 'print' - 'keys' where adapter = %s",
        (rollups.ADAPTER,),
    )
    db.commit()
    assert rollups.refresh(db) is not None
    out = read(db, "core.")
    db.commit()
    return out


def assert_as_from_nothing(db: Any) -> None:
    scoped = read(db, "core.")
    db.commit()
    forced = rollups.refresh(db, force=True)
    assert forced is not None and forced["rows_written"] == 0, forced
    whole = from_nothing(db)
    for table in ORDER:
        assert len(scoped[table]) == len(whole[table]) > 0, table
        for got, want in zip(scoped[table], whole[table], strict=True):
            assert got == want, table


def of_place(db: Any, j: str) -> list[tuple[Any, ...]]:
    """Each row version of one place, digests included. A summary belongs to several places."""
    out: list[tuple[Any, ...]] = []
    for table in [*ORDER, "lobby_rollup_digests"]:
        if table != "lobby_org_summaries":
            out += rows(db, f"select ctid::text, xmin::text from core.{table}"
                            " where jurisdiction_id = %s order by 1", j)  # fmt: skip
    return out


# Each change: the SQL, and the places it must open. {j} stays literal for the kinds in Python.

CHANGES: dict[str, tuple[list[str], str]] = {
    "state-report-new": ([], "or"),
    "state-report-amended": (
        ["update core.lobby_reports set compensation_low = 1, changed_at = now()"
         " where source_key in ('tx:7', 'tx:50')"],
        "tx",
    ),
    "state-report-removed": (
        ["update core.lobby_reports set removed_at = now(), changed_at = now()"
         " where source_key in ('or:11', 'or:12') or source_key like 'or:busy:%'"],
        "or",
    ),
    "washington-report": (
        ["update core.lobby_reports set compensation = 77, changed_at = now()"
         " where source_key = 'synth-wa-17'"],
        "wa",
    ),
    "federal-new": ([], "us"),
    "federal-removed": (
        ["delete from core.lda_activities where filing_uuid in"
         " (select filing_uuid from core.lda_filings where client_id = 7100)",
         "delete from core.lda_filings where client_id = 7100"],
        "us",
    ),
    "org-merged-everywhere": (
        [f"update core.orgs set merged_into = '{org_id(8)}' where id = '{org_id(52)}'"],
        "us,or,tx,wa",
    ),
    "org-merged-in-one": ([], "or"),
    "org-renamed-everywhere": (
        [f"update core.orgs set name = 'Renamed' where id = '{org_id(8)}'"],
        "us,or,tx,wa",
    ),
    "bill-linked": ([LINK.format(j=OR, which="r.source_key like '%2' and b.base_number = 5")],
                    "or"),
    "place-new": ([], "id"),
    "place-removed": (["delete from core.lobby_sources where jurisdiction_id = '" + OR + "'"],
                      "or"),
}  # fmt: skip


def make(db: Any, ids: dict[str, str], change: str) -> None:
    for sql in CHANGES[change][0]:
        one(db, sql)
    if change == "state-report-new":
        fresh = org(db, "Brand New Client")  # an organization only this state uses
        for n, who in enumerate((fresh, ids["acme"], org_id(52))):
            one(
                db,
                "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw,"
                " lobbyist_name, period_start, period_end, compensation, source_key, filer_key,"
                " source_url, content_hash) values (%s, %s, 'New', 'New lobbyist', '2026-03-01',"
                " '2026-03-31', 50, %s, 'or-new', 'https://or.example/new', 'x')",
                OR, who, f"or:new:{n}",
            )  # fmt: skip
    if change == "federal-new":
        filing(db, 3, 31, Q2, income="5000", posted="2025-07-20", ftype="Q2")
    if change == "org-merged-in-one":
        one(
            db,
            "update core.lobby_reports set org_id = %s where source_key = 'or:3'",
            org(db, "Once Apart", org_id(9)),
        )
    if change == "place-new":
        add_state(db, "id", OR.replace(":or/", ":id/"), EXACT)


@pytest.mark.parametrize("change", list(CHANGES))
def test_a_scoped_refresh_equals_one_from_nothing(
    conn: Any,  # noqa: F811
    four: dict[str, str],
    change: str,
) -> None:
    assert rollups.refresh(conn) is not None
    make(conn, four, change)
    opened = CHANGES[change][1].split(",")
    ids = {"us": US, "wa": WA, "or": OR, "tx": TX}
    before = {a: of_place(conn, j) for a, j in ids.items() if a not in opened}
    counts = rollups.refresh(conn)
    assert counts is not None
    assert sorted(counts["sources_moved"].split(",")) == sorted(opened)
    for abbr, was in before.items():
        assert of_place(conn, ids[abbr]) == was, abbr  # not one row of another place was written
    if change not in ("place-new", "place-removed"):
        assert counts["orgs_recomputed"] < 30 and counts["filers_recomputed"] < 90, counts
    assert_as_from_nothing(conn)


def test_a_run_of_scoped_refreshes(conn: Any, four: dict[str, str]) -> None:  # noqa: F811
    assert rollups.refresh(conn) is not None
    for change, (_, opened) in CHANGES.items():
        if change == "place-removed":
            continue
        make(conn, four, change)
        for abbr in opened.split(","):
            j = {"us": US, "wa": WA}.get(abbr, OR.replace(":or/", f":{abbr}/"))
            assert rollups.refresh(conn, place=j) is not None, (change, abbr)
    assert rollups.refresh(conn) is None  # each change reached every place it had to
    assert_as_from_nothing(conn)


def test_a_state_run_reads_no_federal_table(
    conn: Any,  # noqa: F811
    four: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert rollups.refresh(conn) is not None
    ran: list[str] = []
    real = rollups._Timed.execute

    def note(self: Any, sql: str, args: Any = ()) -> None:
        ran.append(sql)
        real(self, sql, args)

    monkeypatch.setattr(rollups._Timed, "execute", note)
    make(conn, four, "state-report-new")
    assert rollups.refresh(conn, place=OR) is not None
    assert ran and not [s for s in ran if "core.lda_" in s]
    ran.clear()
    make(conn, four, "federal-new")
    assert rollups.refresh(conn, place=US) is not None
    assert ran and not [s for s in ran if "core.lobby_reports" in s or "core.lobby_bill_links" in s]


# The digests stored before ----------------------------------------------------------------------


def test_the_stored_federal_digests_are_carried_over(conn: Any, seeded: dict[str, str]) -> None:  # noqa: F811
    seed(conn, SMALL)
    assert rollups.refresh(conn) is not None
    before = of_place(conn, US)
    assert store_legacy(conn) > 500
    # Washington first, as either may come first: it is recomputed once, the federal side is not.
    washington = rollups.refresh(conn, place=WA)
    assert washington is not None and washington["orgs_recomputed"] > 100
    federal = rollups.refresh(conn, place=US)
    assert federal is not None
    assert (federal["orgs_recomputed"], federal["filers_recomputed"]) == (0, 0)
    assert one(conn, "select count(*) from core.lobby_rollup_digests where jurisdiction_id = ''"
               ) == 0  # fmt: skip
    kept = [r for r in of_place(conn, US) if r in before]
    assert len(kept) >= len(before) - one(
        conn, "select count(*) from core.lobby_rollup_digests where jurisdiction_id = %s", US
    )  # only digests were written
    assert rollups.refresh(conn) is None
    assert_matches_oracle(conn)


def test_an_old_digest_that_no_longer_holds_is_recomputed(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
) -> None:
    seed(conn, SMALL)
    assert rollups.refresh(conn) is not None
    store_legacy(conn)
    filing(conn, 3, 31, Q2, income="5000", posted="2025-07-20", ftype="Q2")
    federal = rollups.refresh(conn, place=US)
    assert federal is not None and 0 < federal["orgs_recomputed"] < 5
    rollups.refresh(conn)
    assert_matches_oracle(conn)


def test_a_place_removed_before_its_first_scoped_run_is_cleaned(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
) -> None:
    """Right after the migration the only cursor is the one K-957 kept for all places."""
    seed(conn, SMALL)
    assert rollups.refresh(conn) is not None
    store_legacy(conn)
    owner = pg8000.dbapi.connect(
        host=HOST, database=one(conn, "select current_database()"), user="kestrel",
        password="kestrel",
    )  # fmt: skip
    try:
        cur = owner.cursor()
        cur.execute(
            "delete from ingest.cursors where adapter = %s and jurisdiction_id <> ''",
            (rollups.ADAPTER,),
        )
        path = (
            Path(__file__).parents[3] / "packages/schema/alembic/versions/k959_state_lobbying.sql"
        )
        for statement in re.sub(r"--.*", "", path.read_text()).split(";"):
            if "insert into" in statement:
                cur.execute(statement)
        owner.commit()
    finally:
        owner.close()
    one(conn, "delete from core.lobby_sources where jurisdiction_id = %s", WA)
    # The federal run comes first, as it does every hour, and deletes the digests stored before.
    assert rollups.refresh(conn, place=US) is not None
    assert of_place(conn, WA) == []
    assert one(conn, "select count(*) from core.lobby_rollup_digests where jurisdiction_id = ''"
               ) == 0  # fmt: skip
    assert_as_from_nothing(conn)


# One issue, one name ----------------------------------------------------------------------------


def test_issues_that_differ_only_in_case_or_spacing_are_one(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
) -> None:
    keys = [
        l2(conn, "P1", month, "1001", org_id=seeded["ever"], compensation="1", report=900 + month,
           reg=1001)
        for month in (7, 8, 9, 10)
    ]  # fmt: skip
    written = [["Health Care", "Health care"], ["health  care "], ["HEALTH CARE", "Parks"],
               ["Health care"]]  # fmt: skip
    for key, words in zip(keys, written, strict=True):
        one(conn, "update core.lobby_reports set subjects = %s where source_key = %s", words, key)
    assert rollups.refresh(conn) is not None
    total = one(conn, "select issues from core.lobby_jurisdiction_periods"
                      " where jurisdiction_id = %s", WA)  # fmt: skip
    total = json.loads(total) if isinstance(total, str) else total
    health = [i for i in total if i["code"].lower().split() == ["health", "care"]]
    assert health == [{"code": "Health Care", "label": "Health Care", "reports": 4, "orgs": 1}]
    assert "Health Care" in one(
        conn,
        "select issues from core.lobby_org_periods where org_id = %s and jurisdiction_id = %s",
        seeded["ever"],
        WA,
    )
    stored = rows(conn, "select subjects from core.lobby_reports where source_key = any(%s)"
                        " order by period_start", keys)  # fmt: skip
    assert [r[0] for r in stored] == written  # the source's words stay as written
    # More reports with another spelling change the count, never the name.
    key = l2(conn, "P1", 11, "1001", org_id=seeded["ever"], compensation="1", report=950, reg=1001)
    one(conn, "update core.lobby_reports set subjects = '{Health care}' where source_key = %s", key)
    counts = rollups.refresh(conn)
    assert counts is not None and counts["sources_moved"] == "wa"
    assert_as_from_nothing(conn)


# Ranges and missing amounts ---------------------------------------------------------------------


def test_exact_ranged_and_missing_amounts_stay_apart(conn: Any, seeded: dict[str, str]) -> None:  # noqa: F811
    ensure_state(conn, "tx")
    conn.commit()
    rollups.register(conn, TX, "tx-lobby")
    cases: dict[str, list[tuple[Any, Any, Any]]] = {  # exact, low, high
        "exact": [(100, None, None), (50, None, None)],
        "nothing": [(0, None, None)],
        "mixed": [(100, None, None), (None, 10, 20), (None, None, None)],
        "open": [(None, 10, 20), (None, 500, None)],
        "zero range": [(None, 0, 0)],
        "missing": [(None, None, None), (None, None, None)],
    }
    want = {  # spend, low, high, reports that gave no amount
        "exact": (150, None, None, 0),
        "nothing": (0, None, None, 0),
        "mixed": (None, 110, 120, 1),
        "open": (None, 510, None, 0),
        "zero range": (None, 0, 0, 0),
        "missing": (None, None, None, 2),
    }
    for name, amounts in cases.items():
        who = org(conn, name)
        for n, (exact, low, high) in enumerate(amounts):
            one(
                conn,
                "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw,"
                " lobbyist_name, period_start, period_end, compensation, compensation_low,"
                " compensation_high, source_key, filer_key, source_url, content_hash) values"
                " (%s, %s, %s, 'L', '2025-01-01', '2025-12-31', %s, %s, %s, %s, %s, 'u', 'x')",
                TX, who, name, exact, low, high, f"tx:{name}:{n}", f"tx-{name}",
            )  # fmt: skip
    assert rollups.refresh(conn) is not None
    org_rows = rows(
        conn,
        "select name, spend, spend_low, spend_high, reports_no_amount from core.lobby_org_periods"
        " where jurisdiction_id = %s",
        TX,
    )
    assert {r[0]: tuple(r[1:]) for r in org_rows} == want
    filer_rows = rows(
        conn,
        "select substr(filer_key, 4), compensation, compensation_low, compensation_high,"
        " reports_no_amount from core.lobby_filer_periods where jurisdiction_id = %s",
        TX,
    )
    assert {r[0]: tuple(r[1:]) for r in filer_rows} == want
    total = rows(
        conn,
        "select spend, spend_low, spend_high, reports_no_amount from"
        " core.lobby_jurisdiction_periods where jurisdiction_id = %s",
        TX,
    )
    assert total == [(None, Decimal(770), None, 3)]
    listed = one(conn, "select filer_list from core.lobby_org_periods where name = 'mixed'")
    listed = json.loads(listed) if isinstance(listed, str) else listed
    assert [(f["amount"], f["low"], f["high"]) for f in listed] == [(None, 110, 120)]
    # Neither Washington nor the federal side uses the new columns.
    assert one(conn, "select count(*) from core.lobby_org_periods where jurisdiction_id <> %s and"
               " (spend_low, spend_high, reports_no_amount) is distinct from (null, null, null)",
               TX) == 0  # fmt: skip


# A rollup that was running ----------------------------------------------------------------------


def finished(db: Any, adapter: str, j: str) -> None:
    one(
        db,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version,"
        " finished_at) values (%s, %s, 'live', 'succeeded', 't', clock_timestamp())",
        adapter,
        j,
    )


@pytest.fixture
def other(conn: Any) -> Iterator[Any]:  # noqa: F811
    c = pg8000.dbapi.connect(
        host=HOST,
        database=one(conn, "select current_database()"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    yield c
    c.close()


def test_a_refused_load_is_rolled_up_by_the_next_one(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
    other: Any,
    capsys: pytest.CaptureFixture[str],
) -> None:
    add_state(conn, "or", OR, EXACT)
    count = "select count(*) from core.lobby_jurisdiction_periods where jurisdiction_id = %s"
    lock = other.cursor()
    lock.execute("select pg_advisory_lock(%s)", (rollups.LOCK,))
    finished(conn, "or-lobby", OR)
    assert rollups.refresh_quietly(conn, source=(OR, "or-lobby")) is None
    assert "another rollup is running" in capsys.readouterr().out
    assert one(conn, count, OR) == 0
    lock.execute("select pg_advisory_unlock(%s)", (rollups.LOCK,))
    other.commit()
    # The next hourly federal load takes it along, though it names only its own place.
    counts = rollups.refresh_quietly(conn, source=(US, "us-lda"))
    assert counts is not None and counts["sources_moved"] == "us,or"
    assert one(conn, count, OR) > 0
    assert one(conn, count, WA) == 0  # Washington's load has not finished: its own call comes
    assert rollups.refresh_quietly(conn, source=(US, "us-lda")) is None


def test_a_running_rollup_takes_the_load_that_finished_meanwhile(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
    other: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_state(conn, "or", OR, EXACT)
    refused: list[Any] = []

    def load(kind: str, number: int) -> None:
        if not refused:
            finished(other, "or-lobby", OR)
            refused.append(rollups.refresh_quietly(other, source=(OR, "or-lobby")))

    monkeypatch.setattr(rollups, "_batch_done", load)
    counts = rollups.refresh_quietly(conn, source=(WA, "wa-pdc"))
    assert refused == [None]
    assert counts is not None and counts["sources_moved"] == "wa,or"


def test_one_places_failure_leaves_the_others(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = rollups._org_batch

    def broken(cur: Any, place: Any, batch: int) -> int:
        if place.federal:
            cur.execute("select 1 / 0")
        return real(cur, place, batch)

    monkeypatch.setattr(rollups, "_org_batch", broken)
    with pytest.raises(RuntimeError, match="us: org batch 1 of 1 failed"):
        rollups.refresh(conn)
    assert one(conn, "select count(*) from core.lobby_org_periods where jurisdiction_id = %s",
               WA) > 0  # fmt: skip
    monkeypatch.setattr(rollups, "_org_batch", real)
    counts = rollups.refresh(conn)
    assert counts is not None and counts["sources_moved"] == "us"
    assert_matches_oracle(conn)
