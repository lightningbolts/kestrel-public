"""Date boundary (AGENTS.md rule 7): a legislative date is the date in the jurisdiction's zone."""

import os
from datetime import UTC, date, datetime, timedelta, timezone

import pg8000.dbapi
import pytest
from kestrel_ingest.dates import legislative_date

PACIFIC = "America/Los_Angeles"
# A jurisdiction no source uses, so the test runs on a database that already holds real data
# (for example after a backfill). Everything it writes is rolled back.
TEST_JURISDICTION = "ocd-jurisdiction/country:us/state:zz/government"


def test_wa_action_at_1130_pm_pacific_winter() -> None:
    # 11:30 PM PST on March 4, 2026 is 07:30 UTC on March 5.
    assert legislative_date(datetime(2026, 3, 5, 7, 30, tzinfo=UTC), PACIFIC) == date(2026, 3, 4)


def test_wa_action_at_1130_pm_pacific_summer() -> None:
    # 11:30 PM PDT on April 14, 2026 is 06:30 UTC on April 15.
    assert legislative_date(datetime(2026, 4, 15, 6, 30, tzinfo=UTC), PACIFIC) == date(2026, 4, 14)


def test_offset_given_by_the_source() -> None:
    pst = timezone(timedelta(hours=-8))
    assert legislative_date(datetime(2026, 3, 4, 23, 30, tzinfo=pst), PACIFIC) == date(2026, 3, 4)


def test_naive_time_is_rejected() -> None:
    with pytest.raises(ValueError, match="time zone"):
        legislative_date(datetime(2026, 3, 4, 23, 30), PACIFIC)


def test_stored_date_does_not_move_with_the_session_time_zone() -> None:
    host = os.environ.get("KESTREL_DB_HOST", "localhost")
    conn = pg8000.dbapi.connect(
        host=host,
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    acted_on = legislative_date(datetime(2026, 3, 5, 7, 30, tzinfo=UTC), PACIFIC)
    try:
        cur = conn.cursor()
        cur.execute("set local timezone = 'Pacific/Kiritimati'")  # UTC+14
        cur.execute(
            "insert into core.jurisdictions"
            " values (%s, 'state', 'Test State', 'zz', null, %s, 'Test Legislature', null)",
            (TEST_JURISDICTION, PACIFIC),
        )
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, '2025-2026', '2025-26', 'biennium', true) returning id",
            (TEST_JURISDICTION,),
        )
        session_id = cur.fetchone()[0]
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'HB', 1000, 'HB 1000', 't', 'introduced', '\\x00', now())"
            " returning id",
            (TEST_JURISDICTION, session_id),
        )
        bill_id = cur.fetchone()[0]
        cur.execute(
            "insert into core.bill_actions (bill_id, ordinal, acted_on, description, action_hash)"
            " values (%s, 1, %s, 'First reading', '\\x01') returning acted_on",
            (bill_id, acted_on),
        )
        assert cur.fetchone()[0] == date(2026, 3, 4)
        cur.execute("set local timezone = 'UTC'")
        cur.execute("select acted_on from core.bill_actions where bill_id = %s", (bill_id,))
        assert cur.fetchone()[0] == date(2026, 3, 4)
    finally:
        conn.rollback()
        conn.close()
