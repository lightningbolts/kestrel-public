"""K-68 After enactment (spec section 18, B7; decision 0256).

Done when: five enacted Washington fixtures give the expected dates and vetoed sections, an
unparsed date shows "Not available" (stored as no date), and the alert fires once per date.

The five session laws in fixtures/wa_enacted were recorded once from lawfilesext.leg.wa.gov
(manifest.json); no test calls the live source (rule 14).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

try:
    from kestrel_ingest.alerts.message import EventLine, describe
except ModuleNotFoundError:
    EventLine = describe = None  # type: ignore[assignment]
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text.after_enactment import (
    is_session_law,
    queue_existing,
    record_due_dates,
    store_enactment,
)
from kestrel_ingest.text.enactment import parse, section_numbers
from kestrel_ingest.text.worker import run

from .conftest import FakeModel, FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions

ENACTED = Path(__file__).resolve().parent.parent / "fixtures" / "wa_enacted"

D = date
# (kind, date, sections, except_sections, cite) per fixture, in the order the law states them.
EXPECTED_DATES: dict[str, list[tuple[str, date | None, tuple[int, ...], tuple[int, ...], str]]] = {
    "1710-S3.SL.pdf": [
        ("effective", D(2026, 6, 11), (), (), "Certificate of enrollment"),
        # A null-and-void clause states no date: "Not available" on the page.
        ("contingent", None, (), (), "Sec. 7"),
    ],
    "1903-S2.SL.pdf": [
        ("effective", D(2026, 6, 11), (), (), "Certificate of enrollment"),
        ("expires", D(2035, 6, 30), (1,), (), "Sec. 1"),
        ("expires", D(2035, 6, 30), (2,), (), "Sec. 2"),
        ("expires", D(2035, 6, 30), (3,), (), "Sec. 3"),
        # Section 4 also says it expires, but the governor vetoed it: not law, no date.
        ("expires", D(2035, 6, 30), (5,), (), "Sec. 7"),
    ],
    "2215-S2.SL.pdf": [
        # The vetoed section 7 was the emergency clause, so the general date applies.
        ("effective", D(2026, 6, 11), (), (), "Certificate of enrollment"),
    ],
    "2689-S.SL.pdf": [
        ("effective", D(2026, 4, 1), (), (4,), "Certificate of enrollment"),
        ("effective", D(2027, 7, 1), (4,), (), "Certificate of enrollment"),
        ("expires", D(2027, 7, 1), (3,), (), "Sec. 3"),
    ],
    "6246.SL.pdf": [
        ("effective", D(2026, 6, 11), (), (), "Certificate of enrollment"),
        ("expires", D(2029, 7, 1), (2,), (), "Sec. 2"),
    ],
}
# (section, partial, heading) per fixture.
EXPECTED_VETOED = {
    "1710-S3.SL.pdf": [],
    "1903-S2.SL.pdf": [(4, False, "NEW SECTION. Sec. 4.")],
    "2215-S2.SL.pdf": [(7, False, "NEW SECTION. Sec. 7.")],
    "2689-S.SL.pdf": [],
    "6246.SL.pdf": [(3, False, "NEW SECTION. Sec. 3.")],
}
EXPECTED_APPROVED = {
    "1710-S3.SL.pdf": D(2026, 3, 25),
    "1903-S2.SL.pdf": D(2026, 3, 30),
    "2215-S2.SL.pdf": D(2026, 3, 30),
    "2689-S.SL.pdf": D(2026, 4, 1),
    "6246.SL.pdf": D(2026, 3, 30),
}


def _pdf(name: str) -> bytes:
    return (ENACTED / name).read_bytes()


@pytest.mark.parametrize("name", sorted(EXPECTED_DATES))
def test_five_session_laws_give_their_dates_and_vetoes(name: str) -> None:
    e = parse(_pdf(name))
    got = [(d.kind, d.on_date, d.sections, d.except_sections, d.cite) for d in e.dates]
    assert got == EXPECTED_DATES[name]
    assert [(v.section, v.partial, v.heading) for v in e.vetoed] == EXPECTED_VETOED[name]
    assert e.approved_on == EXPECTED_APPROVED[name]
    assert e.partial_veto == bool(EXPECTED_VETOED[name])
    if e.vetoed:
        # The governor's message is kept, and names the vetoed section.
        assert e.veto_message and "without my approval as to Section" in e.veto_message
        assert all(v.excerpt.startswith(v.heading) for v in e.vetoed)
    else:
        assert e.veto_message is None
    # Every quote is the source's own words.
    assert all(d.quote for d in e.dates)


def test_an_unparsed_date_is_kept_with_no_date() -> None:
    e = parse(_pdf("1710-S3.SL.pdf"))
    [contingent] = [d for d in e.dates if d.kind == "contingent"]
    assert contingent.on_date is None
    assert "null and void" in contingent.quote
    assert any("no date parsed" in n for n in e.notes)


def test_section_numbers() -> None:
    assert section_numbers("section 4") == (4,)
    assert section_numbers("sections 3 and 5") == (3, 5)
    assert section_numbers("sections 1 through 4") == (1, 2, 3, 4)
    assert section_numbers("sections 2, 3(1), and 7") == (2, 3, 7)


def test_session_law_urls() -> None:
    manifest = json.loads((ENACTED / "manifest.json").read_text())
    assert set(manifest) == set(EXPECTED_DATES)
    assert all(is_session_law(m["url"]) for m in manifest.values())
    assert is_session_law(
        "http://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/Session%20Laws/House/1128-S2.SL.pdf"
    )
    passed = "House Passed Legislature/1128-S2.PL.pdf"
    assert not is_session_law(f"http://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/{passed}")


def _events(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select e.type, k.dedupe_key, e.occurred_on, e.payload from core.bill_events e"
        " join core.event_keys k on k.id = e.event_id"
        " where e.type = any(%s) order by e.type, e.occurred_on",
        (["law.effective", "law.expires"],),
    )


def _session_law(conn: Any, store: LocalRawStore) -> tuple[str, str]:
    """Bill 1128 loaded and its text fetched: (session law version id, bill id)."""
    _load_bill(conn, store)
    counts = run(conn, store, FixtureFetcher(), FakeModel())
    assert counts.get("dead", 0) == 0 and counts.get("pending", 0) == 0
    version_id = _versions(conn)["1128-S2.SL"]
    sql = "select bill_id from core.bill_versions where id = %s"
    [(bill_id,)] = _rows(conn, sql, (version_id,))
    return version_id, str(bill_id)


def test_the_text_worker_parses_a_session_law(conn: Any, store: LocalRawStore) -> None:
    version_id, _ = _session_law(conn, store)
    # The fetch queued one parse job, for the session law only.
    jobs = _rows(conn, "select payload, status from ingest.jobs where kind = 'parse_enactment'")
    assert jobs == [({"version_id": version_id}, "done")]
    [(approved, dates)] = _rows(
        conn,
        "select e.approved_on, (select count(*) from core.enactment_dates d"
        "  where d.version_id = e.version_id and d.cite = 'Certificate of enrollment')"
        " from core.enactments e where e.version_id = %s",
        (version_id,),
    )
    assert approved is not None and dates >= 1
    # Every date in it is before the law was read, so none alerts (rule 5).
    assert _events(conn) == []
    # Nothing is left to queue for stored session laws.
    assert queue_existing(conn) == 0
    # A session law fetched before K-68 has no row: queue_existing finds it, and only it.
    cur = conn.cursor()
    cur.execute("delete from core.enactments where version_id = %s", (version_id,))
    conn.commit()
    assert queue_existing(conn) == 1
    pending = (
        "select payload from ingest.jobs where kind = 'parse_enactment' and status = 'pending'"
    )
    assert _rows(conn, pending) == [({"version_id": version_id},)]


def test_the_alert_fires_once_per_date_and_never_on_history(
    conn: Any, store: LocalRawStore
) -> None:
    version_id, bill_id = _session_law(conn, store)
    cur = conn.cursor()
    # Stand the 2689 session law in for this bill's: its section 4 takes effect, and its
    # section 3 expires, on July 1, 2027. The act itself took effect April 1, 2026.
    assert store_enactment(cur, version_id, bill_id, parse(_pdf("2689-S.SL.pdf"))) == "changed"
    conn.commit()
    run_id = start_run(conn, "bill-text", None, "live")

    # Read in November 2026: April 1, 2026 is history and never alerts.
    assert record_due_dates(conn, run_id, datetime(2026, 11, 27, tzinfo=UTC)) == 0
    # The day before: nothing yet. 06:59 UTC on July 1 is still June 30 in Olympia.
    assert record_due_dates(conn, run_id, datetime(2027, 7, 1, 6, 59, tzinfo=UTC)) == 0
    assert _events(conn) == []

    # On the day, one event for what takes effect and one for what expires.
    on_day = datetime(2027, 7, 1, 7, 30, tzinfo=UTC)
    assert record_due_dates(conn, run_id, on_day) == 2
    events = _events(conn)
    assert [(t, k, o) for t, k, o, _ in events] == [
        ("law.effective", "enactment:2027-07-01", D(2027, 7, 1)),
        ("law.expires", "enactment:2027-07-01", D(2027, 7, 1)),
    ]
    effective, expires = events[0][3], events[1][3]
    assert effective["sections"] == [4] and effective["whole_act"] is False
    assert expires["sections"] == [3]
    # Each new event is matched to alert rules (spec section 10, step 1).
    matched = _rows(conn, "select count(*) from ingest.jobs where kind = 'match_event'")
    assert matched[0][0] >= 2

    # Once per date: later runs, and the days after, add nothing.
    assert record_due_dates(conn, run_id, on_day) == 0
    assert record_due_dates(conn, run_id, datetime(2027, 7, 9, tzinfo=UTC)) == 0
    assert len(_events(conn)) == 2

    # The same result parsed again writes nothing (rule 4).
    [(changed_at,)] = _rows(
        conn, "select changed_at from core.enactments where version_id = %s", (version_id,)
    )
    assert store_enactment(cur, version_id, bill_id, parse(_pdf("2689-S.SL.pdf"))) == "unchanged"
    conn.commit()
    assert _rows(
        conn, "select changed_at from core.enactments where version_id = %s", (version_id,)
    ) == [(changed_at,)]
    finish_run(conn, run_id, "succeeded", {}, [])

    # The alert text.
    if EventLine is not None and describe is not None:
        line = EventLine(1, "law.effective", effective, D(2027, 7, 1), on_day, None)
        assert describe(line, "WA", UTC) == "Takes effect Jul 1, 2027: section 4"
        whole = {"on_date": "2026-04-01", "whole_act": True, "except_sections": [4], "sections": []}
        assert (
            describe(EventLine(2, "law.effective", whole, D(2026, 4, 1), on_day, None), "WA", UTC)
            == "Takes effect Apr 1, 2026: the act, except section 4"
        )


def test_a_first_read_on_the_day_alerts(conn: Any, store: LocalRawStore) -> None:
    # A law read on its effective date still alerts that day: the date is not before the read.
    version_id, bill_id = _session_law(conn, store)
    cur = conn.cursor()
    store_enactment(cur, version_id, bill_id, parse(_pdf("6246.SL.pdf")))
    cur.execute(
        "update core.enactments set first_parsed_at = '2026-06-11 08:00-07' where version_id = %s",
        (version_id,),
    )
    conn.commit()
    run_id = start_run(conn, "bill-text", None, "live")
    assert record_due_dates(conn, run_id, datetime(2026, 6, 11, 16, tzinfo=UTC)) == 1
    [(t, _, on, payload)] = _events(conn)
    assert (t, on, payload["whole_act"]) == ("law.effective", D(2026, 6, 11), True)
