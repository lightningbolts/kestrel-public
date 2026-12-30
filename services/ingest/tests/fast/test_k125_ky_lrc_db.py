"""K-125 Kentucky Legislative Record runner against a scratch database (decision 0238).

Every payload was recorded once from `apps.legislature.ky.gov/record/26rs/` (tests/fixtures/ky_lrc;
rule 14). The Record keeps no history of a page, so the earlier states the tests need are made
from the recorded pages inside the tests: HB 869 as it stood before April 15 (its last two
action days taken off) and a proceedings page with an earlier compile stamp.

The recorded proceedings and lists name about 1,700 bills; only eight were recorded, so the
runner is limited to those through `only_recorded`, which wraps the real parsers.

Checked here: a first run is a silent backfill; the same payloads again write nothing (the vote
history PDFs answer 304 and their stored copies are read again); a before-and-after pair writes
exactly the expected events; an in-session poll with no change costs the two proceedings pages;
and out of session the runner reads once a day.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ky_lrc import live, parse
from kestrel_ingest.adapters.ky_lrc.parse import KY, SOURCE, Proceedings, page_url
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ky_lrc"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())
RECORDED = {name for name in MANIFEST if name.endswith(".html") and re.match(r"^[hs]", name)}
BILLS = {n for n in RECORDED if not n.startswith(("house_", "senate_"))}
APR15 = datetime(2026, 4, 16, 0, 30, tzinfo=UTC)  # 8:30 PM Eastern, April 15 (sine die)
STAMP = b"11/16/2026 9:31 AM"


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def routes(**override: bytes) -> dict[str, Recorded]:
    out = {}
    for name, entry in MANIFEST.items():
        if name == "conditional_check":
            continue
        body = override.get(name.replace(".", "_").replace("-", "_"), None) or fixture(name)
        out[entry["url"]] = Recorded(
            body,
            entry["media_type"] or "text/html",
            etag=entry["etag"],
            last_modified=entry["last_modified"],
            status=entry["status"],
        )
    return out


@pytest.fixture(autouse=True)
def only_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    """The runner reads only the eight recorded bills of the ~1,700 the real pages name."""
    real_list, real_proceedings = parse.listed_bills, parse.parse_proceedings

    def listed(body: bytes) -> list[str]:
        return [p for p in real_list(body) if p in BILLS]

    def proceedings(body: bytes) -> Proceedings:
        day = real_proceedings(body)
        return dataclasses.replace(day, lines=tuple(x for x in day.lines if x.page in BILLS))

    monkeypatch.setattr(live, "listed_bills", listed)
    monkeypatch.setattr(live, "parse_proceedings", proceedings)


def seed(conn: Any) -> None:
    ensure_state(conn, "ky")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026RS', '2026 Regular Session', 'regular', true,"
        " '2026-01-06', '2026-04-15')",
        (KY,),
    )
    conn.commit()


def before_april_15(body: bytes) -> bytes:
    """HB 869's page as it stood on April 14: the April 15 and April 27 action rows taken off,
    and the Last Action as it was."""
    text = body.decode()
    for day in ("04/15/26", "04/27/26"):
        text = re.sub(rf"<tr>\s*<th>{re.escape(day)}</th>.*?</tr>", "", text, count=1, flags=re.S)
    return text.encode()


def restamp(body: bytes, stamp: bytes) -> bytes:
    assert STAMP in body
    return body.replace(STAMP, stamp)


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    http = ReplayHttp(routes())
    result = live.run_live(conn, http, store, now=APR15)
    assert_silent_backfill(conn, result)
    assert result is not None
    assert count(conn, "select count(*) from core.bill_source_ids where source = %s", SOURCE) == 8
    # Every list, page and PDF went to the raw store first (rule 3): 4 lists, 8 pages, 6 PDFs,
    # and the 2 proceedings pages the next run compares with.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 20
    votes = count(
        conn,
        "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.bill_type = 'HB' and b.base_number = 1",
    )
    assert votes == 6
    cursor = load_cursor(conn, SOURCE, KY).value
    assert cursor["session"] == "2026RS" and cursor["backfill"] is None
    assert set(cursor["proceedings"]) == {"proceedings_House.html", "proceedings_Senate.html"}


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    assert live.run_live(conn, ReplayHttp(routes()), store, now=APR15) is not None
    # A new compile stamp with the same proceedings: every named bill is read again. The PDFs
    # answer 304 and their stored copies are parsed again; nothing changed, so nothing is written.
    again = ReplayHttp(
        routes(
            proceedings_House_html=restamp(
                fixture("proceedings_House.html"), b"11/17/2026 2:30 AM"
            ),
            proceedings_Senate_html=restamp(
                fixture("proceedings_Senate.html"), b"11/17/2026 2:30 AM"
            ),
        )
    )
    result = live.run_live(conn, again, store, now=APR15 + timedelta(minutes=15))
    assert_idempotent(conn, result)
    assert result is not None
    # The proceedings name seven of the eight bills (not HB 1, which passed in March).
    assert result.counts["unchanged"] == 7 and result.counts["changed"] == 0
    pdfs = [u for u in again.urls if u.endswith(".pdf")]
    assert len(pdfs) == 5  # each answered 304 (ReplayHttp honors the stored ETag)


def test_an_unchanged_poll_reads_only_the_proceedings(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    live.run_live(conn, ReplayHttp(routes()), store, now=APR15)
    http = ReplayHttp(routes())
    result = live.run_live(conn, http, store, now=APR15 + timedelta(minutes=15))
    assert_idempotent(conn, result)
    assert http.urls == [
        page_url("26RS", "proceedings_House.html"),
        page_url("26RS", "proceedings_Senate.html"),
    ]
    assert result is not None and result.counts["proceedings_unchanged"] == 2


def test_a_new_day_writes_exactly_its_events(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    before = routes(
        hb869_html=before_april_15(fixture("hb869.html")),
        proceedings_House_html=restamp(fixture("proceedings_House.html"), b"4/14/2026 9:12 PM"),
        proceedings_Senate_html=restamp(fixture("proceedings_Senate.html"), b"4/14/2026 9:12 PM"),
    )
    assert_silent_backfill(conn, live.run_live(conn, ReplayHttp(before), store, now=APR15))
    result = live.run_live(conn, ReplayHttp(routes()), store, now=APR15 + timedelta(minutes=15))
    assert result is not None and result.counts["changed"] == 1
    # The April 15 row (16 actions: the free conference report, both final votes, enrolment,
    # delivery to the Governor) and the April 27 signature. The stage moves passed_both ->
    # to_executive -> enacted. The roll calls were in the PDF already, so no vote is new.
    assert_changes(
        conn,
        result,
        [("HB 869", "action.added")] * 17
        + [("HB 869", "bill.enacted"), ("HB 869", "stage.changed"), ("HB 869", "stage.changed")],
    )
    cur = conn.cursor()
    cur.execute(
        "select b.stage, b.session_law_cite from core.bills b"
        " where b.bill_type = 'HB' and b.base_number = 869"
    )
    assert tuple(cur.fetchone()) == ("enacted", "2026 Ky. Acts ch. 198")
    conn.commit()


def test_out_of_session_reads_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    nov26 = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
    assert live.run_live(conn, ReplayHttp(routes()), store, now=nov26) is not None
    soon = nov26 + timedelta(minutes=2)
    assert live.run_live(conn, ReplayHttp(routes()), store, now=soon) is None
    later = live.run_live(conn, ReplayHttp(routes()), store, now=nov26 + timedelta(hours=24))
    assert_idempotent(conn, later)


def test_a_failed_bill_is_retried_silently_after_the_backfill(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    broken = routes(hb826_html=b"<html><body>Service unavailable</body></html>")
    result = live.run_live(conn, ReplayHttp(broken), store, now=APR15)
    assert result is not None and result.status == "partial"
    assert run_events(conn, result.run_id) == []
    assert load_cursor(conn, SOURCE, KY).value["retry"]["hb826.html"]["backfill"] is True
    # The next start reads the retry (and nothing else changed): it writes HB 826 silently.
    fixed = live.run_live(conn, ReplayHttp(routes()), store, now=APR15 + timedelta(minutes=15))
    assert fixed is not None and fixed.status == "succeeded"
    assert run_events(conn, fixed.run_id) == []
    assert fixed.counts["changed"] == 1
    assert load_cursor(conn, SOURCE, KY).value["retry"] == {}


def test_no_session_stops_the_run(conn: Any, store: LocalRawStore) -> None:
    ensure_state(conn, "ky")
    conn.commit()
    with pytest.raises(RuntimeError, match="no dated Kentucky session"):
        live.run_live(conn, ReplayHttp(routes()), store, now=APR15)


def test_current_session(conn: Any) -> None:
    seed(conn)
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2027RS', '2027 Regular Session', 'regular', true,"
        " '2027-01-05', '2027-03-30')",
        (KY,),
    )
    conn.commit()
    assert live.current_session(conn, date(2026, 11, 26)).identifier == "2026RS"  # type: ignore[union-attr]
    assert live.current_session(conn, date(2027, 1, 5)).identifier == "2027RS"  # type: ignore[union-attr]
