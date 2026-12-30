# ruff: noqa: E501  (the seed SQL below is written one statement a line, as the fixtures read it)
"""K-594: each legislature's executive orders, hearings, and code, for the dashboards maps.

Seeds: the K-11 and K-51 seeds (test_dashboards.SEEDS), plus the Washington orders, hearings,
sign-ins, and code below. Congress gets the U.S. Code's titles and no orders or hearings, so its
order and hearing counts are no data (null), never 0. docs/decisions/0622-law-layers-on-maps.md
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ml.dashboards.law import law_rows, refresh_law
from test_dashboards import DB, SEEDS, _admin, _connect, rows

from scripts.testing import scratch_db as scratch_dbs

WA = "ocd-jurisdiction/country:us/state:wa/government"
US = "ocd-jurisdiction/country:us/government"
# 10 AM Pacific on 20 November 2026: Washington's today is the 20th.
NOW = datetime(2026, 11, 20, 18, 0, tzinfo=UTC)

LAW_SEED = f"""
-- Two newer sessions the counts must skip (K-595): one seeded ahead with no date or bills, which
-- counts from 1 January 2027, after today; and one that has started but has no bills yet.
insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-000000000a27', '{WA}', '2027-2028', '2027-28 session', 'biennium', true, null, null),
  ('00000000-0000-7000-8000-000000000a26', '{WA}', '2026', '2026 regular session', 'regular', true, '2026-01-12', '2026-03-12');

insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
overriding system value values
  (9401, 'wa-governor-eo', '{WA}', 'live', 'succeeded', '2026-11-19 12:00Z', '2026-11-19 12:01Z', 'test'),
  (9402, 'wa-wslws-hearings', '{WA}', 'live', 'succeeded', '2026-11-20 06:00Z', '2026-11-20 06:02Z', 'test'),
  (9403, 'wa-rcw', '{WA}', 'live', 'succeeded', '2026-11-16 03:00Z', '2026-11-16 03:30Z', 'test'),
  (9404, 'wa-governor-eo', '{WA}', 'live', 'failed', '2026-11-20 12:00Z', '2026-11-20 12:01Z', 'test');

-- Orders: two in the last 30 days (one on today), one earlier this year, one last year, and one
-- dated after today, which no window counts.
insert into core.executive_orders (jurisdiction_id, number, title, signed_on, status, source_url,
                                   content_hash, changed_at, last_run_id) values
  ('{WA}', '26-05', 'Today', '2026-11-20', 'in_effect', 'https://x/5', '\\x05', now(), 9401),
  ('{WA}', '26-04', 'This month', '2026-10-25', 'in_effect', 'https://x/4', '\\x04', now(), 9401),
  ('{WA}', '26-01', 'Spring', '2026-03-01', 'in_effect', 'https://x/1', '\\x01', now(), 9401),
  ('{WA}', '25-09', 'Last year', '2025-12-30', 'expired', 'https://x/9', '\\x09', now(), 9401),
  ('{WA}', '26-06', 'Postdated', '2026-11-25', 'in_effect', 'https://x/6', '\\x06', now(), 9401);

-- Hearings: three ahead (the third past 14 days, and one more cancelled), two held this session,
-- one held before the session began.
insert into core.hearings (id, jurisdiction_id, starts_at, status, source_key, content_hash, last_run_id) values
  ('00000000-0000-7000-8000-00000000e001', '{WA}', '2026-11-20 16:00Z', 'scheduled', 'h1', '\\x01', 9402),
  ('00000000-0000-7000-8000-00000000e002', '{WA}', '2026-12-03 18:00Z', 'scheduled', 'h2', '\\x02', 9402),
  ('00000000-0000-7000-8000-00000000e003', '{WA}', '2026-12-04 18:00Z', 'scheduled', 'h3', '\\x03', 9402),
  ('00000000-0000-7000-8000-00000000e004', '{WA}', '2026-11-24 18:00Z', 'cancelled', 'h4', '\\x04', 9402),
  ('00000000-0000-7000-8000-00000000e005', '{WA}', '2026-02-10 18:00Z', 'held', 'h5', '\\x05', 9402),
  ('00000000-0000-7000-8000-00000000e006', '{WA}', '2025-03-10 18:00Z', 'held', 'h6', '\\x06', 9402),
  ('00000000-0000-7000-8000-00000000e007', '{WA}', '2024-03-10 18:00Z', 'held', 'h7', '\\x07', 9402);
insert into core.hearing_items (id, hearing_id, ordinal, item_kind, description) values
  ('00000000-0000-7000-8000-00000000f005', '00000000-0000-7000-8000-00000000e005', 1, 'public_hearing', 'x'),
  ('00000000-0000-7000-8000-00000000f006', '00000000-0000-7000-8000-00000000e006', 1, 'public_hearing', 'x'),
  ('00000000-0000-7000-8000-00000000f007', '00000000-0000-7000-8000-00000000e007', 1, 'public_hearing', 'x');
insert into core.orgs (id, name, normalized_name) values
  ('00000000-0000-7000-8000-00000000a594', 'Acme Union', 'acme union');
-- Sign-ins: 3 people for an organization and 4 individuals this session; 9 before it.
insert into core.testimony (hearing_item_id, org_id, position, mode, people_count, source_key) values
  ('00000000-0000-7000-8000-00000000f005', '00000000-0000-7000-8000-00000000a594', 'pro', 'testify', 3, 't5'),
  ('00000000-0000-7000-8000-00000000f007', '00000000-0000-7000-8000-00000000a594', 'pro', 'testify', 9, 't7');
insert into core.testimony_counts (hearing_item_id, position, mode, individual_count) values
  ('00000000-0000-7000-8000-00000000f006', 'con', 'position_only', 4);

-- The code: two live titles of 40 and 2 sections, one removed title, and Congress's one title.
insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, source_url, official_url,
                                depth, section_count, last_run_id, removed_at) values
  ('{WA}', 'RCW 49', 'title', '049', 'https://x', 'https://x', 0, 40, 9403, null),
  ('{WA}', 'RCW 1', 'title', '001', 'https://x', 'https://x', 0, 2, 9403, null),
  ('{WA}', 'RCW 99', 'title', '099', 'https://x', 'https://x', 0, 7, 9403, '2026-01-01'),
  ('{US}', '42 U.S.C.', 'title', '042', 'https://x', 'https://x', 0, 11, null, null);
"""

# Two bills of the current session change three cites between them; a bill of the last session
# changes another, which this session's count leaves out.
LINK_SEED = f"""
with b as (
  select id, session_id, row_number() over (order by identifier) as n from core.bills
   where jurisdiction_id = '{WA}' and removed_at is null
     and session_id in ('00000000-0000-7000-8000-000000000a25', '00000000-0000-7000-8000-000000000a23')
), pick as (
  (select id, 'now' as tag from b where session_id = '00000000-0000-7000-8000-000000000a25' order by n limit 2)
  union all
  (select id, 'old' from b where session_id = '00000000-0000-7000-8000-000000000a23' order by n limit 1)
), v as (
  insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
  select id, 'k594', 'Original', 1, 'https://x/' || id from pick returning id, bill_id
), s as (
  insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
  select v.id, 1, 'Sec. 1.', 'x', 0, 1 from v returning id, version_id
)
insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
select '{WA}', c.cite, 'amends', v.bill_id, v.id, s.id
  from v join s on s.version_id = v.id join pick p on p.id = v.bill_id
  cross join lateral (
    select unnest(case when p.tag = 'old' then array['RCW 70.01.010']
      when p.id = (select min(id::text)::uuid from pick where tag = 'now')
        then array['RCW 49.46.020', 'RCW 49.46.130'] else array['RCW 49.46.020', 'RCW 1.04.010'] end) as cite
  ) c;
"""


@pytest.fixture(scope="module")
def ml() -> Iterator[Any]:
    """A scratch copy of the test database with the dashboard and law seeds."""
    name = f"{DB}_law{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in SEEDS:
                su.cursor().execute(seed.read_text())
            su.cursor().execute(LAW_SEED)
            su.cursor().execute(LINK_SEED)
            # Force a real statement failure only on the second date, between US and WA.
            su.cursor().execute(
                "alter table ml.law_counts add constraint reject_idaho_tomorrow"
                " check (abbr <> 'id' or local_today <> date '2026-11-21')"
            )
            su.commit()
        finally:
            su.close()
        conn = _connect(name, "kestrel_ml")
        try:
            refresh_law(conn, NOW)
            conn.commit()
            yield conn
        finally:
            conn.close()
    finally:
        scratch_dbs.release(name)


COLS = (
    "abbr, local_today, session_start, orders_total, orders_30d, orders_year, newest_order_on,"
    " orders_source, hearings_upcoming, hearings_held, signins, hearings_source, code_sections,"
    " code_changed, code_bills, code_source"
)


def law(conn: Any, abbr: str) -> dict[str, Any]:
    names = [c.strip() for c in COLS.split(",")]
    got = rows(conn, f"select {COLS} from ml.law_counts where abbr = %s", (abbr,))
    assert len(got) == 1, abbr
    return {k: (json.loads(v) if isinstance(v, str) and k.endswith("source") else v)
            for k, v in zip(names, got[0], strict=True)}  # fmt: skip


def test_one_row_per_legislature(ml: Any) -> None:
    every = rows(ml, "select count(*) from core.jurisdictions where kind in"
                     " ('federal', 'state', 'district', 'territory')")[0][0]  # fmt: skip
    assert rows(ml, "select count(*) from ml.law_counts")[0][0] == every


def test_orders_count_each_window_in_the_states_own_day(ml: Any) -> None:
    wa = law(ml, "wa")
    assert wa["local_today"] == date(2026, 11, 20)
    assert wa["orders_total"] == 5
    assert wa["orders_30d"] == 2  # today and 25 October; the postdated order is not counted
    assert wa["orders_year"] == 3
    assert wa["newest_order_on"] == date(2026, 11, 25)
    # The newest good read of the source; the failed run after it is not a read.
    assert wa["orders_source"]["adapter"] == "wa-governor-eo"
    assert wa["orders_source"]["asOf"].startswith("2026-11-19T12:01")


def test_hearings_count_the_next_14_days_and_this_session(ml: Any) -> None:
    wa = law(ml, "wa")
    # 20 Nov (earlier today counts, as on the list) and 3 Dec; 4 Dec is day 15; the cancelled
    # hearing is not counted.
    assert wa["hearings_upcoming"] == 2
    # The newest started session with bills, not the empty 2026 or the unstarted 2027-2028 (K-595).
    assert wa["session_start"] == date(2025, 1, 13)
    assert wa["hearings_held"] == 2  # February 2026 and March 2025, not March 2024
    assert wa["signins"] == 7  # 3 people for Acme and 4 individuals; never the 9 before
    assert wa["hearings_source"]["adapter"] == "wa-wslws-hearings"


def test_code_counts_live_titles_and_this_sessions_bills(ml: Any) -> None:
    wa = law(ml, "wa")
    assert wa["code_sections"] == 42
    assert wa["code_changed"] == 3
    assert wa["code_bills"] == 2
    assert wa["code_source"]["adapter"] == "wa-rcw"


def test_no_records_is_no_data_not_zero(ml: Any) -> None:
    us = law(ml, "us")
    assert us["orders_total"] is None and us["orders_30d"] is None
    assert us["hearings_upcoming"] is None and us["signins"] is None
    assert us["code_sections"] == 11
    assert us["code_changed"] == 0  # a code is stored, so no change is a real 0
    assert us["code_source"] is None  # no run wrote it


def test_a_second_run_writes_the_same_rows(ml: Any) -> None:
    before = law_rows(ml, NOW)
    refresh_law(ml, NOW)
    ml.commit()
    assert law_rows(ml, NOW) == before
    assert rows(ml, "select count(*) from ml.law_counts")[0][0] == len(before)


def test_refresh_matches_all_fixture_counts(ml: Any) -> None:
    original = Path(__file__).with_name("fixtures") / "k898_before.sql"
    expected = sorted(
        rows(
            ml, original.read_text(), (NOW, ["federal", "state", "district", "territory"], 14, 730)
        )
    )
    assert refresh_law(ml, NOW) == len(expected)
    assert rows(ml, f"select jurisdiction_id, {COLS} from ml.law_counts order by 1") == expected


def test_failed_legislature_keeps_its_previous_row(
    ml: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    before = rows(ml, "select * from ml.law_counts where abbr = 'id'")
    assert len(before) == 1
    tomorrow = NOW.replace(day=21)
    expected = sorted(row for row in law_rows(ml, tomorrow) if row[1] != "id")
    failed: list[str] = []
    try:
        assert refresh_law(ml, tomorrow, failed=failed) == len(expected)
        assert failed == ["law:id"]
        assert "Idaho" in capsys.readouterr().err
        assert rows(ml, "select * from ml.law_counts where abbr = 'id'") == before
        assert (
            rows(
                ml,
                f"select jurisdiction_id, {COLS} from ml.law_counts where abbr <> 'id' order by 1",
            )
            == expected
        )
    finally:
        refresh_law(ml, NOW)
