"""K-957: the light lobbying rollup (decision 0859) equals the K-939 one-transaction rollup (the
oracle in test_k957_oracle.py) row for row: on the hand-built seed, on a synthetic set with every
case the rules name, and on the recorded LDA and PDC fixtures. Then each kind of input is changed,
added, removed, merged or relinked, and the incremental result must equal a fresh oracle run."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import US, ensure_state
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import rollups
from test_k07_live_db import DB, HOST
from test_k939_lobby_rollups import Q1, Q2, conn, filing, l2, one, rows, seeded  # noqa: F401
from test_k957_oracle import ORDER, oracle_rows, read
from test_k957_synthetic import SMALL, org_id, seed

TABLES = list(ORDER)


@pytest.fixture
def small_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Many batches even on test data."""
    monkeypatch.setattr(rollups, "BATCH", 40)


@pytest.fixture
def synth(conn: Any, seeded: dict[str, str], small_batches: None) -> dict[str, str]:  # noqa: F811
    seed(conn, SMALL)
    return seeded


def assert_matches_oracle(
    db: Any,
    *,
    keep: Callable[[str, tuple[Any, ...]], bool] | None = None,
) -> None:
    expected = oracle_rows(db)
    actual = read(db, "core.")
    db.commit()
    for table in TABLES:
        want = [r for r in expected[table] if keep is None or keep(table, r)]
        got = [r for r in actual[table] if keep is None or keep(table, r)]
        if want != got:
            missing = [r for r in want if r not in got][:3]
            extra = [r for r in got if r not in want][:3]
            pytest.fail(
                f"{table}: {len(want)} expected, {len(got)} written;"
                f" missing {missing}; extra {extra}"
            )
    assert sum(len(v) for v in expected.values()) > 0


def xmins(db: Any) -> dict[str, list[tuple[Any, ...]]]:
    out = {
        t: rows(db, f"select {ORDER[t]}, xmin::text from core.{t} order by {ORDER[t]}")
        for t in TABLES
    }
    out["digests"] = rows(
        db, "select kind, key, xmin::text from core.lobby_rollup_digests order by kind, key"
    )
    return out


# Same answers ------------------------------------------------------------------------------------


def test_the_seed_equals_the_oracle(conn: Any, seeded: dict[str, str]) -> None:  # noqa: F811
    assert rollups.refresh(conn) is not None
    assert_matches_oracle(conn)


def test_the_synthetic_set_equals_the_oracle(conn: Any, synth: dict[str, str]) -> None:  # noqa: F811
    counts = rollups.refresh(conn)
    assert counts is not None
    assert counts["batches"] > 10  # the work really was split
    assert counts["lobby_org_periods"] > 500 and counts["lobby_filer_periods"] > 500
    assert_matches_oracle(conn)


def respell_issues(db: Any) -> None:
    """K-959: the recorded reports write one issue with different capitals, which K-939 counted as
    two. Give the oracle one spelling (not all capitals, then the first in byte order), so that
    every column, the merged issues and their counts included, is still compared exactly."""
    words = [r[0] for r in rows(db, "select distinct unnest(subjects) from core.lobby_reports")]
    shown: dict[str, str] = {}
    for word in sorted(words, key=lambda w: (w == w.upper(), w.encode())):
        shown.setdefault(" ".join(word.lower().split()), " ".join(word.split()))
    changed = 0
    for word in words:
        name = shown[" ".join(word.lower().split())]
        if name != word:
            one(
                db,
                "update core.lobby_reports set subjects = array_replace(subjects, %s, %s)",
                word,
                name,
            )
            changed += 1
    assert changed  # the fixture holds the case


def test_the_recorded_sources_equal_the_oracle(conn: Any, tmp_path: Path) -> None:  # noqa: F811
    from test_k245_pdc_lobbying import Site, seed_registrations
    from test_k245_pdc_lobbying import load as load_pdc
    from test_k246_lda import REPORTS, backfill

    backfill(conn, tmp_path, REPORTS)
    seed_registrations(conn, DirStore(tmp_path / "pdc"))
    load_pdc(conn, DirStore(tmp_path / "pdc"), Site())
    counts = rollups.refresh(conn)
    assert counts is not None and counts["lobby_org_periods"] > 50
    respell_issues(conn)
    assert_matches_oracle(conn)


# Each kind of input, changed after a first run ---------------------------------------------------

# Each case: SQL run on the seeded and synthetic set, with {name} for a seeded id and {o:N} for
# the Nth synthetic org. Loaders move changed_at with the content (rule 4); relinks and merges do
# not, and the rollup must follow them anyway.
CHANGES: dict[str, list[str]] = {
    "report-amount": [
        "update core.lobby_reports set compensation = compensation + 1, changed_at = now()"
        " where source_key like 'pdc-l2:P1:%' or source_key = 'synth-wa-17'",
    ],
    "report-added": [],  # written in Python below
    "report-removed": [
        "update core.lobby_reports set removed_at = now(), changed_at = now()"
        " where source_key in ('synth-wa-25', 'synth-wa-26')"
        " or source_key like 'pdc-l2:S1:2025-01%'",
    ],
    "report-relinked": [
        "update core.lobby_reports set org_id = '{beacon}' where source_key = 'synth-wa-40'",
    ],
    "filing-added": [],  # written in Python below
    "filing-deleted": [
        "delete from core.lda_bill_mentions where filing_uuid in (select filing_uuid from"
        " core.lda_filings where document_url like '%/synth/1_5')",
        "delete from core.lda_activity_lobbyists where filing_uuid in (select filing_uuid from"
        " core.lda_filings where document_url like '%/synth/1_5')",
        "delete from core.lda_activities where filing_uuid in (select filing_uuid from"
        " core.lda_filings where document_url like '%/synth/1_5')",
        "delete from core.lda_filings where document_url like '%/synth/1_5'",
    ],
    "activity-changed": [
        "update core.lda_activities set issue_code = 'ENE', government_entities = '{FCC}'"
        " where filing_uuid in (select filing_uuid from core.lda_filings"
        "  where document_url like '%/synth/2_3')",
        "update core.lda_filings set changed_at = now() where document_url like '%/synth/2_3'",
    ],
    "lobbyist-added-and-position": [
        "insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id,"
        " covered_position) select filing_uuid, 1, 77, 'Counsel' from core.lda_filings"
        " where document_url like '%/synth/3_1' on conflict do nothing",
        "update core.lda_activity_lobbyists set covered_position = 'Senate aide'"
        " where lobbyist_id = 100010",
        "update core.lda_filings set changed_at = now()",
    ],
    "lobbyist-renamed": [
        "update core.lda_lobbyists set name = 'Pat Doe-Smith', changed_at = now() where id = 77",
        "update core.lda_lobbyists set name = 'Renamed ' || id, changed_at = now()"
        " where id between 100001 and 100009",
    ],
    "mention-relinked": [
        "update core.lda_bill_mentions set bill_id = '{hr}' where base_number = 20007",
        "update core.lda_bill_mentions set bill_id = null where base_number = 20011",
    ],
    "link-relinked": [
        "update core.lobby_bill_links set bill_id = (select id from core.bills"
        "  where identifier = 'HB 20001') where bill_id = '{hb}' and org_id = '{ever_north}'",
        "update core.lobby_bill_links set evidence = '{{\"reports\": []}}'::jsonb"
        " where evidence->'reports'->0->>'source_key' = 'synth-wa-50'",
    ],
    "link-deleted": [
        "delete from core.lobby_bill_links where org_id = '{ever}'",
        "delete from core.lobby_bill_links"
        " where evidence->'reports'->0->>'source_key' like 'synth-wa-6%'",
    ],
    "l3-year": [
        "update core.lobby_employer_years set total_expenses = 99999, changed_at = now()"
        " where source_key in ('E1-2025', 'synth-ey-14')",
        "update core.lobby_employer_years set org_id = '{acme}' where source_key = 'synth-ey-21'",
    ],
    "employment-contractor": [
        "update core.lobby_employments set contractor_pdc_id = null, changed_at = now()"
        " where source_key = '1002-2025'",
        "update core.lobby_employments set contractor_pdc_id = 'SP9', changed_at = now()"
        " where source_key like 'synth-emp-1_-2025'",
    ],
    "firm-status": [
        # Firm One stops reporting income in Q2: Firm Two's Q2 report is no longer a subcontract.
        "update core.lda_filings set income = 0, changed_at = now()"
        " where registrant_id = 1 and period_start = '2025-04-01'",
        "update core.lda_filings set income = 0, changed_at = now()"
        " where registrant_id = 100007 and period_start = '2024-07-01'",
    ],
    "org-merged": [
        "update core.orgs set merged_into = '{acme}' where id = '{firm3}'",
        "update core.orgs set merged_into = '{o:5}' where id in ('{o:44}', '{o:45}')",
    ],
    "org-unmerged": [
        "update core.orgs set merged_into = null where id in ('{acme_corp}', '{o:590}')",
    ],
    "org-renamed": [
        "update core.orgs set name = 'Acme Holdings' where id = '{acme}'",
        "update core.orgs set name = 'Renamed Synth ' || id where name like 'Synth Org 1_'",
    ],
    "issue-label": [
        "insert into core.lda_issue_codes (code, label) values ('TAX', 'Taxation')"
        " on conflict (code) do update set label = 'Taxation, again'",
        "update core.lda_issue_codes set label = 'Relabelled' where code = 'SY3'",
    ],
    "read-time": [
        "update core.lda_filings set raw_object_id = (select max(id) from ingest.raw_objects)"
        " where document_url like '%/synth/4_2'",
        "update core.lobby_reports set raw_object_id = (select min(id) from ingest.raw_objects)"
        " where source_key = 'synth-wa-72'",
    ],
    # Two rows trading a value: every sum over the values alone stays the same.
    "l3-orgs-swapped": [
        "with p as (select a.source_key as ak, a.org_id as ao, b.source_key as bk, b.org_id as bo"
        "  from core.lobby_employer_years a join core.lobby_employer_years b on b.year = a.year"
        "   and b.org_id <> a.org_id and coalesce(b.total_expenses, b.compensation)"
        "       <> coalesce(a.total_expenses, a.compensation)"
        "  order by 1, 3 limit 1)"
        " update core.lobby_employer_years y"
        " set org_id = case when y.source_key = p.ak then p.bo else p.ao end"
        " from p where y.source_key in (p.ak, p.bk)",
    ],
    "mention-bills-swapped": [
        "with m as (select x.ctid as tid, x.*, f.client_id from core.lda_bill_mentions x"
        "   join core.lda_filings f using (filing_uuid) where x.bill_id is not null),"
        " p as (select a.tid as at, a.bill_id as ab, b.tid as bt, b.bill_id as bb"
        "  from m a join m b on b.client_id = a.client_id and b.filing_uuid > a.filing_uuid"
        "   and b.ordinal = a.ordinal and b.bill_id <> a.bill_id"
        "  order by a.filing_uuid, b.filing_uuid, 1, 3 limit 1)"
        " update core.lda_bill_mentions x"
        " set bill_id = case when x.ctid = p.at then p.bb else p.ab end"
        " from p where x.ctid in (p.at, p.bt)",
    ],
    "client-relinked-and-self": [
        "update core.lda_clients set org_id = '{acme}' where id = 1000003",
        "update core.lda_clients set self_select = true, changed_at = now() where id = 1000004",
        "update core.lda_registrants set org_id = '{o:300}' where id = 100002",
    ],
}


def _fill(sql: str, ids: dict[str, str]) -> str:
    for n in range(SMALL["O"], 0, -1):
        sql = sql.replace(f"{{o:{n}}}", org_id(n))
    for name, value in ids.items():
        sql = sql.replace(f"{{{name}}}", value)
    return sql.replace("{{", "{").replace("}}", "}")


@pytest.mark.parametrize("change", list(CHANGES))
def test_each_change_equals_a_fresh_oracle(conn: Any, synth: dict[str, str], change: str) -> None:  # noqa: F811
    first = rollups.refresh(conn)
    assert first is not None
    keys = first["keys"]
    for sql in CHANGES[change]:
        one(conn, _fill(sql, synth))
    if change == "report-added":
        l2(
            conn,
            "Q1",
            5,
            "1003",
            org_id=synth["ever_north"],
            compensation="4000",
            report=705,
            reg=1003,
        )
        l2(conn, "SP3", 7, "77", org_id=org_id(9), compensation="15", report=9_000_001)
    if change == "filing-added":
        filing(conn, 3, 31, Q2, income="5000", posted="2025-07-20", ftype="Q2")
        filing(conn, 1, 11, Q1, income="125000", posted="2025-06-01", ftype="1A")  # amends again
    counts = rollups.refresh(conn)
    assert counts is not None, "the fingerprint missed the change"
    assert_matches_oracle(conn)
    if change not in ("issue-label", "lobbyist-added-and-position"):
        assert counts["keys_skipped"] > keys // 2, counts  # only what changed is recomputed


# Only what changed -------------------------------------------------------------------------------


def test_unchanged_inputs_write_zero_rows(conn: Any, synth: dict[str, str]) -> None:  # noqa: F811
    assert rollups.refresh(conn) is not None
    before = xmins(conn)
    assert before["digests"]
    assert rollups.refresh(conn) is None  # the fingerprints match: nothing read, nothing written
    assert xmins(conn) == before
    # A load that rewrites a row with the same content moves changed_at only: the digests
    # match, so no key is recomputed and no row is written.
    one(conn, "update core.lobby_reports set changed_at = now() where source_key = 'synth-wa-3'")
    counts = rollups.refresh(conn)
    assert counts is not None
    assert (counts["orgs_recomputed"], counts["filers_recomputed"], counts["rows_written"]) == (
        0,
        0,
        0,
    )
    assert xmins(conn) == before
    # --force recomputes every key and still writes no row that is already right.
    forced = rollups.refresh(conn, force=True)
    assert forced is not None
    assert forced["orgs_recomputed"] + forced["filers_recomputed"] == forced["keys"]
    assert forced["rows_written"] == 0
    assert xmins(conn) == before


def test_a_new_version_recomputes_every_key(
    conn: Any,  # noqa: F811
    synth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = rollups.refresh(conn)
    assert first is not None
    monkeypatch.setattr(rollups, "ROLLUP_VERSION", "k957-test")
    again = rollups.refresh(conn)
    assert again is not None
    assert again["orgs_recomputed"] + again["filers_recomputed"] >= first["keys"]
    assert again["rows_written"] >= first["keys"]  # each digest is rewritten, rows are not
    assert_matches_oracle(conn)


def test_a_run_stopped_after_batch_k_resumes(
    conn: Any,  # noqa: F811
    synth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stop(kind: str, number: int) -> None:
        if kind == "org" and number == 2:
            raise KeyboardInterrupt("killed")

    monkeypatch.setattr(rollups, "_batch_done", stop)
    with pytest.raises(KeyboardInterrupt):
        rollups.refresh(conn)
    # Three batches were committed, each with its digests. Beside them only the periods being
    # rewritten are marked, with a digest that is never a real one (K-978, decision 0875).
    keys = "from core.lobby_rollup_digests where kind <> 'period'"
    assert one(conn, f"select count(*) {keys}") == 3 * rollups.BATCH
    done = rows(conn, f"select key {keys}")
    marks = rows(conn, "select distinct digest from core.lobby_rollup_digests where kind='period'")
    assert [bytes(r[0]) for r in marks] == [b"\x00"]
    assert one(conn, "select count(distinct org_id) from core.lobby_org_summaries") <= len(done)
    monkeypatch.setattr(rollups, "_batch_done", lambda kind, number: None)
    counts = rollups.refresh(conn)
    assert counts is not None
    assert counts["keys_skipped"] == 3 * rollups.BATCH  # the finished batches are not redone
    assert not rows(conn, "select 1 from core.lobby_rollup_digests where digest = '\\x00'::bytea")
    assert_matches_oracle(conn)


def test_a_failed_batch_never_fails_the_load(
    conn: Any,  # noqa: F811
    synth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    real = rollups._filer_batch

    def broken(cur: Any, sources: Any, batch: int) -> int:
        if batch == 1:
            cur.execute("select 1 / 0")
        return real(cur, sources, batch)

    monkeypatch.setattr(rollups, "_filer_batch", broken)
    assert rollups.refresh_quietly(conn) is None
    assert "filer batch 2 of" in capsys.readouterr().err
    monkeypatch.setattr(rollups, "_filer_batch", real)
    assert rollups.refresh_quietly(conn) is not None  # not checked in MIN_HOURS: it continues
    assert_matches_oracle(conn)


def test_a_new_source_does_not_wait_for_min_hours(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
) -> None:
    """The first loader's rollup must not leave the next loader's pages empty for 20 hours."""
    cur = conn.cursor()
    cur.execute("delete from core.lobby_sources where jurisdiction_id = %s", (WA,))
    conn.commit()
    assert rollups.refresh_quietly(conn, source=(US, "us-lda")) is not None
    count = "select count(*) from core.lobby_jurisdiction_periods where jurisdiction_id = %s"
    assert one(conn, count, WA) == 0
    assert rollups.refresh_quietly(conn, source=(WA, "wa-pdc")) is not None
    assert one(conn, count, WA) > 0
    assert rollups.refresh_quietly(conn, source=(WA, "wa-pdc")) is None  # now it waits


def test_a_stopped_run_leaves_the_read_times(
    conn: Any,  # noqa: F811
    synth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version,"
        " finished_at) values ('us-lda', %s, 'live', 'succeeded', 't', now())",
        US,
    )
    read = "select read_at is not null from core.lobby_sources where jurisdiction_id = %s"
    monkeypatch.setattr(rollups, "_filer_batch", lambda cur, sources, batch: 1 // 0)
    assert rollups.refresh_quietly(conn) is None
    assert one(conn, read, US) is False
    monkeypatch.undo()
    assert rollups.refresh_quietly(conn) is not None
    assert one(conn, read, US) is True


def test_a_source_that_keeps_failing_is_not_retried_every_hour(
    conn: Any,  # noqa: F811
    synth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    real = rollups._filer_batch
    monkeypatch.setattr(rollups, "_filer_batch", lambda cur, sources, batch: 1 // 0)
    for _ in range(rollups.MAX_TRIES):
        assert rollups.refresh_quietly(conn) is None
        assert "filer batch 1 of" in capsys.readouterr().err
    assert rollups.refresh_quietly(conn) is None
    assert "runs stopped early; waiting" in capsys.readouterr().out
    monkeypatch.setattr(rollups, "_filer_batch", real)
    one(
        conn,
        "update ingest.cursors set cursor = cursor || jsonb_build_object('tried',"
        " now() - make_interval(hours => %s)) where adapter = %s",
        rollups.MIN_HOURS + 1,
        rollups.ADAPTER,
    )
    assert rollups.refresh_quietly(conn) is not None
    assert one(
        conn, "select cursor ? 'tries' from ingest.cursors where adapter = 'lobby-rollups'"
    ) is (False)
    assert_matches_oracle(conn)


def test_a_change_undone_after_a_stopped_run_is_undone_in_the_rows(
    conn: Any,  # noqa: F811
    synth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert rollups.refresh(conn) is not None
    change = (
        "update core.lobby_reports set compensation = compensation %s 5 where source_key = '%s'"
    )
    key = "synth-wa-17"
    stamp = one(conn, "select changed_at from core.lobby_reports where source_key = %s", key)
    one(conn, change % ("+", key))
    one(conn, "update core.lobby_reports set changed_at = now() where source_key = %s", key)

    def stop(kind: str, number: int) -> None:
        raise KeyboardInterrupt("killed")

    monkeypatch.setattr(rollups, "_batch_done", stop)
    with pytest.raises(KeyboardInterrupt):
        rollups.refresh(conn)
    monkeypatch.setattr(rollups, "_batch_done", lambda kind, number: None)
    one(conn, change % ("-", key))
    one(conn, "update core.lobby_reports set changed_at = %s where source_key = %s", stamp, key)
    assert rollups.refresh(conn) is not None  # the prints match, but the rows are half changed
    assert_matches_oracle(conn)


def test_the_last_report_without_an_org_or_filer_leaves_the_totals(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
) -> None:
    one(
        conn,
        "insert into core.lobby_reports (jurisdiction_id, client_name_raw, lobbyist_name,"
        " period_start, period_end, compensation, source_key, report_id) values"
        " (%s, 'Nobody', 'No one', '2025-03-01', '2025-03-31', 99, 'loose-1', 990001)",
        WA,
    )
    assert rollups.refresh(conn) is not None
    assert_matches_oracle(conn)
    one(
        conn,
        "update core.lobby_reports set removed_at = now(), changed_at = now()"
        " where source_key = 'loose-1'",
    )
    assert rollups.refresh(conn) is not None
    assert_matches_oracle(conn)


def test_it_refuses_the_transaction_pooler(conn: Any, seeded: dict[str, str]) -> None:  # noqa: F811
    class Pooled:
        transaction_pooled = True

    with pytest.raises(RuntimeError, match="session connection"):
        rollups.refresh(Pooled())


def test_its_own_limits_and_one_run_at_a_time(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: list[tuple[Any, ...]] = []

    def look(kind: str, number: int) -> None:
        seen.append(
            tuple(
                rows(
                    conn,
                    "select current_setting('work_mem'),"
                    " current_setting('statement_timeout'),"
                    " current_setting('lock_timeout')",
                )[0]
            )
        )

    monkeypatch.setattr(rollups, "_batch_done", look)
    default = rows(conn, "select current_setting('work_mem')")[0][0]
    assert rollups.refresh(conn) is not None
    assert seen and set(seen) == {("32MB", "5min", "5s")}
    assert rows(conn, "select current_setting('work_mem')")[0][0] == default  # reset at the end
    assert (
        rows(conn, "select count(*) from pg_class where relname = 'r_us' and relpersistence = 't'")[
            0
        ][0]
        == 0
    )
    # Another rollup holds the lock: this one says so and stops.
    other = pg8000.dbapi.connect(
        host=HOST,
        database=one(conn, "select current_database()"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        other.cursor().execute("select pg_advisory_lock(%s)", (rollups.LOCK,))
        assert rollups.refresh(conn, force=True) is None
        assert "another rollup is running" in capsys.readouterr().out
        # Closing also frees it, but only once the server notices, which can be after the next line.
        other.cursor().execute("select pg_advisory_unlock(%s)", (rollups.LOCK,))
    finally:
        other.close()
    assert rollups.refresh(conn, force=True) is not None
    assert DB  # the template database the scratch copies come from


# Ready for other states --------------------------------------------------------------------------


@pytest.fixture
def oregon(conn: Any, seeded: dict[str, str]) -> Iterator[str]:  # noqa: F811
    ensure_state(conn, "or")
    conn.commit()
    j = str(one(conn, "select id from core.jurisdictions where abbr = 'or' and kind = 'state'"))
    rollups.register(conn, j, "or-sos")
    yield j


def or_report(
    db: Any,
    j: str,
    n: int,
    filer: str,
    org: str | None,
    month: int,
    comp: str,
    *,
    removed: bool = False,
) -> None:
    one(
        db,
        "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw,"
        " lobbyist_name, period_start, period_end, compensation, expenses, subjects,"
        " source_key, filer_key, report_id, source_url, content_hash, removed_at)"
        " values (%s, %s, 'Client', %s, %s, %s, %s, 10, '{Timber}', %s, %s, %s, %s, 'x',"
        " case when %s then now() end)",
        j,
        org,
        f"Oregon lobbyist {filer}",
        date(2025, month, 1),
        date(2025, month, 28),
        Decimal(comp),
        f"or:{n}",
        f"or-{filer}",
        800_000 + n,
        f"https://or.example/{n}",
        removed,
    )


def test_another_state_rolls_up_by_itself(conn: Any, seeded: dict[str, str], oregon: str) -> None:  # noqa: F811
    j = oregon
    # Evergreen lobbies in Oregon too; its Oregon money must never reach its Washington row.
    or_report(conn, j, 1, "A", seeded["ever"], 1, "1000")
    or_report(conn, j, 2, "A", seeded["ever"], 2, "1000")
    or_report(conn, j, 3, "B", seeded["ever_north"], 3, "500")  # merged into Evergreen
    or_report(conn, j, 4, "B", None, 3, "70")  # no org: the state total only
    or_report(conn, j, 5, "B", seeded["ever"], 4, "9999", removed=True)
    counts = rollups.refresh(conn)
    assert counts is not None

    def us_or_wa(table: str, row: tuple[Any, ...]) -> bool:
        if table.startswith("lobby_org_summaries"):
            return row[0] != seeded["ever"]  # its summary lists both states
        if table.startswith("lobby_filer"):
            return not str(row[0]).startswith("or-")
        return j not in row

    assert_matches_oracle(conn, keep=us_or_wa)
    period = rows(
        conn,
        "select spend, basis, reports, filers, filer_list from"
        " core.lobby_org_periods where org_id = %s and jurisdiction_id = %s",
        seeded["ever"],
        j,
    )
    spend, basis, reports, filers, filer_list = period[0]
    assert (Decimal(spend), basis, reports, filers) == (Decimal("2530"), "state-reports", 3, 2)
    filer_list = json.loads(filer_list) if isinstance(filer_list, str) else filer_list
    assert {f["key"] for f in filer_list} == {"or-A", "or-B"}
    # Washington's figure for Evergreen is unchanged (decision 0840: 21,600).
    wa = one(
        conn,
        "select spend from core.lobby_org_periods where org_id = %s and jurisdiction_id = %s",
        seeded["ever"],
        WA,
    )
    assert Decimal(wa) == Decimal("21600")
    total = rows(
        conn,
        "select spend, orgs, filers, changes->>'basis' from"
        " core.lobby_jurisdiction_periods where jurisdiction_id = %s",
        j,
    )
    assert [(Decimal(t[0]), *t[1:]) for t in total] == [(Decimal("2610"), 1, 2, "year-to-date")]
    summary = rows(
        conn,
        "select jurisdictions, filings from core.lobby_org_summaries where org_id = %s",
        seeded["ever"],
    )[0]
    assert sorted(summary[0]) == sorted([WA, j])
    filings = json.loads(summary[1]) if isinstance(summary[1], str) else summary[1]
    assert {f["j"] for f in filings} == {"or", "wa"}
    assert {f["form"] for f in filings if f["j"] == "or"} == {None}
    filer = rows(
        conn,
        "select jurisdiction_id, compensation, clients from"
        " core.lobby_filer_periods where filer_key = 'or-B'",
    )
    assert [(r[0], Decimal(r[1]), r[2]) for r in filer] == [(j, Decimal("570"), 2)]
    assert (
        one(
            conn,
            "select count(*) from core.lobby_jurisdiction_periods where jurisdiction_id = %s",
            US,
        )
        == 2
    )


def test_a_new_filer_key_moves_the_rows(conn: Any, seeded: dict[str, str], oregon: str) -> None:  # noqa: F811
    j = oregon
    or_report(conn, j, 1, "A", seeded["ever"], 1, "1000")
    or_report(conn, j, 3, "B", seeded["ever"], 3, "500")
    or_report(conn, j, 4, "B", None, 3, "70")
    assert rollups.refresh(conn) is not None
    # The loader names report 3's filer anew, moving no changed_at.
    one(conn, "update core.lobby_reports set filer_key = 'or-C' where source_key = 'or:3'")
    counts = rollups.refresh(conn)
    assert counts is not None and counts["keys_skipped"] > 0
    filers = rows(
        conn,
        "select filer_key, compensation, clients from core.lobby_filer_periods"
        " where jurisdiction_id = %s order by filer_key",
        j,
    )
    assert [(k, Decimal(c), n) for k, c, n in filers] == [
        ("or-A", Decimal("1000"), 1),
        ("or-B", Decimal("70"), 1),
        ("or-C", Decimal("500"), 1),
    ]
    filer_list = one(
        conn,
        "select filer_list from core.lobby_org_periods where org_id = %s and jurisdiction_id = %s",
        seeded["ever"],
        j,
    )
    filer_list = json.loads(filer_list) if isinstance(filer_list, str) else filer_list
    assert [f["key"] for f in filer_list] == ["or-A", "or-C"]
    assert one(conn, "select count(*) from core.lobby_rollup_digests where key = 'or-C'") == 1


def test_a_filer_key_is_always_under_its_own_state(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
    oregon: str,
) -> None:
    or_report(conn, oregon, 1, "A", seeded["ever"], 1, "1000")
    one(conn, "update core.lobby_reports set filer_key = '55' where source_key = 'or:1'")
    assert rollups.refresh(conn) is not None
    assert rows(
        conn,
        "select filer_key from core.lobby_filer_summaries where jurisdiction_id = %s",
        oregon,
    ) == [("or-55",)]
