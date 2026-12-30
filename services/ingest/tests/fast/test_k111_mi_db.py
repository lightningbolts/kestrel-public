"""K-111 Michigan fast adapter against a scratch database (decision 0161).

Every payload comes from tests/fixtures/mi_legislature, recorded once from legislature.mi.gov;
no test calls the site (rule 14). The site keeps no history, so the earlier states a test needs
are made here from the recorded files, as tests/fixtures/mi_legislature/README.md lists: a feed
with a later build time, listings cut down to the recorded bills, and HB 4135 as it stood before
the House concurred on September 22, 2026.

Checked here: the first run is a silent backfill; a bill in a new feed build reaches
core.bill_events in that one poll, with exactly the expected events; the same payloads twice
write nothing, and an unchanged feed costs one request; a late poll sweeps the bills it may have
missed; a bill whose payload changed shape fails alone and is retried; and out of session the
runner reads once a day.
"""

from __future__ import annotations

import gzip
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from kestrel_ingest.adapters.mi_legislature.fiscal import page_url
from kestrel_ingest.adapters.mi_legislature.live import ensure_mi, run_live
from kestrel_ingest.adapters.mi_legislature.parse import (
    FEED_URL,
    HOST,
    MI,
    OPS,
    SOURCE,
    BillName,
    listing_url,
    service_url,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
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

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mi_legislature"
NOW = datetime(2026, 11, 26, 20, 0, tzinfo=UTC)  # 3:00 PM in Lansing
ETAG = '"af9996dbf57cdd1:0"'
MODIFIED = "Wed, 25 Nov 2026 15:58:48 GMT"
BUILT = "Wed, 25 Nov 2026 10:58:48 GMT"
FEED_BILLS = [
    "2025-HB-4135",
    "2025-HB-4961",
    "2026-SB-1126",
    "2026-SB-1218",
    "2026-SB-1225",
    "2026-SB-1226",
    "2026-SB-1227",
    "2026-SB-1228",
    "2026-SB-1229",
    "2026-SB-1230",
    "2026-SB-1231",
    "2026-SB-1232",
    "2026-SB-1233",
    "2026-SB-1234",
]
NEW_BILL = "2026-HB-6489"  # introduced November 12, not in the feed
_NS = "http://www.legislature.mi.gov/LITWebServices/"


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def _name(object_name: str) -> BillName:
    name = BillName.parse(object_name)
    assert name is not None
    return name


# --- payloads made from the recorded files ------------------------------------------------------


def feed(built: str | None = None) -> Recorded:
    """The recorded feed; with `built`, the same items in a later build."""
    body = read("feed.xml.gz")
    etag, modified = ETAG, MODIFIED
    if built is not None:
        body = body.replace(BUILT.encode(), built.encode())
        etag, modified = '"later"', built
    return Recorded(body, "text/xml", etag=etag, last_modified=modified)


def listing(chamber: str, keep: set[str]) -> Recorded:
    """One chamber's recorded listing, cut down to the bills in `keep`."""
    text = read(f"listing-{chamber}.html.gz").decode()
    pieces = text.split("<br>")
    kept = []
    for piece in pieces:
        m = re.search(r">(\d{4})-([HS])IB-(\d+)\.pdf<", piece)
        if m is None or f"{m[1]}-{m[2]}B-{int(m[3])}" in keep:
            kept.append(piece)
    return Recorded("<br>".join(kept).encode(), "text/html")


def wrapped(inner: str) -> bytes:
    return (
        f'<?xml version="1.0" encoding="utf-8"?>\n<string xmlns="{_NS}">{escape(inner)}</string>'
    ).encode()


def unwrap(body: bytes) -> str:
    return ET.fromstring(body).text or ""


def hb4135_before() -> dict[str, bytes]:
    """HB 4135 as it stood before the House concurred in the Senate's amendments: its history
    up to November 13, 2025, and its first three versions."""
    history = ET.fromstring(unwrap(read("2025-HB-4135-history.xml.gz")))
    for row in list(history):
        if (row.findtext("HistoryDate") or "") >= "2026-09-22":
            history.remove(row)
    documents = ET.fromstring(unwrap(read("2025-HB-4135-documents.xml.gz")))
    for row in list(documents):
        if int(row.findtext("BillVersionValue") or 0) > 3:
            documents.remove(row)
    return {
        "history": wrapped(ET.tostring(history, encoding="unicode")),
        "documents": wrapped(ET.tostring(documents, encoding="unicode")),
    }


def routes(
    bills: list[str],
    *,
    built: str | None = None,
    listed: list[str] | None = None,
    override: dict[str, dict[str, bytes]] | None = None,
) -> ReplayHttp:
    out: dict[str, Recorded] = {FEED_URL: feed(built)}
    keep = set(listed if listed is not None else bills)
    for chamber in ("House", "Senate"):
        out[listing_url("2025-2026", chamber)] = listing(chamber, keep)
    for object_name in set(bills) | keep:
        name = _name(object_name)
        for part, op in OPS.items():
            body = (override or {}).get(object_name, {}).get(part)
            out[service_url(op, name)] = Recorded(
                body if body is not None else read(f"{object_name}-{part}.xml.gz"), "text/xml"
            )
        # The bill page, read with each bill for its fiscal analyses (K-478).
        out[page_url(name)] = Recorded(read(f"{object_name}-page.html.gz"), "text/html")
    return ReplayHttp(out)


def in_session(conn: Any) -> None:
    """The 103rd Legislature's dates, as Open States gives them, so every start is a poll."""
    ensure_mi(conn, "2025-2026")
    conn.cursor().execute(
        "update core.sessions set start_date = '2025-01-08', end_date = '2026-12-31'"
        " where jurisdiction_id = %s and identifier = '2025-2026'",
        (MI,),
    )
    conn.commit()


def run(conn: Any, http: ReplayHttp, store: LocalRawStore, now: datetime) -> RunResult:
    result = run_live(conn, http, store, now=now)
    assert result is not None
    return result


def cursor(conn: Any) -> dict[str, Any]:
    value = load_cursor(conn, SOURCE, MI).value
    conn.commit()
    return value


# --- tests --------------------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    bills = [*FEED_BILLS, NEW_BILL]
    http = routes(bills)
    result = run(conn, http, store, NOW)
    assert_silent_backfill(conn, result)
    assert result.counts["changed"] == 15
    # One feed read, two listings, four calls and the bill page (K-478) per bill; every payload
    # stored raw (rule 3).
    assert result.counts["requests"] == 1 + 2 + 5 * 15
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id)
        == 78
    )
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", MI) == 15
    saved = cursor(conn)
    assert "backfill" not in saved and saved["built"] == BUILT
    assert sorted(saved["known"]) == sorted(bills)
    # The bills carry Michigan's stage, versions, and sponsors.
    assert (
        count(
            conn,
            "select count(*) from core.bills where identifier = 'HB 4961' and stage = 'enacted'"
            " and session_law_cite = 'PA 24 of 2025'",
        )
        == 1
    )
    assert count(conn, "select count(*) from core.bill_versions") == 6 + 6 + 13
    assert count(conn, "select count(*) from core.bill_sponsors where name_raw = 'A. Bollin'") == 1


def test_a_bill_in_a_new_feed_build_reaches_events_in_one_poll(
    conn: Any, store: LocalRawStore
) -> None:
    """Change detection: HB 4135 before the House concurred, then the feed names it."""
    in_session(conn)
    before = routes(FEED_BILLS, override={"2025-HB-4135": hb4135_before()})
    assert_silent_backfill(conn, run(conn, before, store, NOW))
    after = routes(FEED_BILLS, built="Thu, 26 Nov 2026 20:01:00 GMT")
    result = run(conn, after, store, NOW + timedelta(minutes=2))
    assert_changes(
        conn,
        result,
        [("HB 4135", "action.added")] * 7
        + [("HB 4135", "bill.enacted")]
        + [("HB 4135", "stage.changed")] * 2
        + [("HB 4135", "version.added")] * 3,
    )
    # One feed read and four calls for each of the 14 bills it names: within the 5 minutes.
    assert result.counts["requests"] == 1 + 5 * 14  # four calls and the bill page (K-478)
    assert (
        count(
            conn,
            "select count(*) from core.bills where identifier = 'HB 4135' and stage = 'enacted'"
            " and session_law_cite = 'PA 106 of 2026'",
        )
        == 1
    )


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    assert_silent_backfill(conn, run(conn, routes(FEED_BILLS), store, NOW))
    rebuilt = routes(FEED_BILLS, built="Thu, 26 Nov 2026 20:01:00 GMT")
    again = run(conn, rebuilt, store, NOW + timedelta(minutes=2))
    assert_idempotent(conn, again)
    assert again.counts["unchanged"] == 14 and again.counts["changed"] == 0
    # The next poll finds the feed unchanged: one conditional GET, a 304, nothing stored.
    quiet = run(conn, rebuilt, store, NOW + timedelta(minutes=4))
    assert_idempotent(conn, quiet)
    assert quiet.counts["requests"] == 1 and quiet.counts["feed_unchanged"] == 1
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", quiet.run_id) == 0
    )


def test_a_late_poll_sweeps_the_bills_it_may_have_missed(conn: Any, store: LocalRawStore) -> None:
    """HB 6489 is not in the backfill's listing. A poll 10 minutes after the last one (more than
    the feed's 5-minute window) finds the feed unchanged and sweeps: the listings now name HB 6489,
    and it is read as a live bill."""
    in_session(conn)
    assert_silent_backfill(conn, run(conn, routes(FEED_BILLS), store, NOW))
    http = routes(FEED_BILLS, listed=[*FEED_BILLS, NEW_BILL])
    result = run(conn, http, store, NOW + timedelta(minutes=10))
    assert result.status == "succeeded", result.errors
    assert result.counts["feed_gap"] == 1 and result.counts["sweep_new"] == 1
    events = run_events(conn, result.run_id)
    assert ("HB 6489", "bill.introduced") in events
    assert {bill for bill, _ in events} == {"HB 6489"}
    assert cursor(conn)["sweep_pending"] is False
    # Swept today: the next on-time poll reads only the feed.
    later = run(conn, http, store, NOW + timedelta(minutes=12))
    assert later.counts["requests"] == 1


def test_a_bill_whose_payload_changed_shape_fails_alone_and_is_retried(
    conn: Any, store: LocalRawStore
) -> None:
    in_session(conn)
    before = routes(FEED_BILLS, override={"2025-HB-4135": hb4135_before()})
    assert_silent_backfill(conn, run(conn, before, store, NOW))
    broken = routes(
        FEED_BILLS,
        built="Thu, 26 Nov 2026 20:01:00 GMT",
        override={"2025-HB-4135": {"history": b"<html><body>Service unavailable</body></html>"}},
    )
    failed = run(conn, broken, store, NOW + timedelta(minutes=2))
    assert failed.status == "partial"
    assert [e["ref"] for e in failed.errors] == ["2025-HB-4135"]
    assert "ShapeChanged" in failed.errors[0]["error"]
    assert run_events(conn, failed.run_id) == []
    assert cursor(conn)["retry"] == {"2025-HB-4135": {"backfill": False, "attempts": 1}}
    fixed = routes(FEED_BILLS, built="Thu, 26 Nov 2026 20:01:00 GMT")
    retried = run(conn, fixed, store, NOW + timedelta(minutes=4))
    assert retried.counts["feed_unchanged"] == 1
    assert_changes(
        conn,
        retried,
        [("HB 4135", "action.added")] * 7
        + [("HB 4135", "bill.enacted")]
        + [("HB 4135", "stage.changed")] * 2
        + [("HB 4135", "version.added")] * 3,
    )
    assert cursor(conn)["retry"] == {}


def with_items(body: bytes, bills: list[str]) -> bytes:
    """The feed with one more item per bill, linked as the feed links its own items."""
    items = "".join(
        f"<item><title>{b}</title><link>{HOST}/Bills/Bill?ObjectName={b}</link>"
        f"<description>Last Action: 11/28/2026</description></item>"
        for b in bills
    )
    return body.replace(b"</channel>", items.encode() + b"</channel>")


def test_padded_numbers_and_a_document_listed_twice_write_once(
    conn: Any, store: LocalRawStore
) -> None:
    """K-253, the 2026-11-29 live run: the API now names SB 1 '2025-SB-0001' (ShapeChanged on
    every bill under 1000), and lists HB 6376's one document twice (23505 on core.bill_versions'
    unique (bill_id, source_version_key)). Both write, once, under the unpadded key, and a
    second read of the same payloads writes nothing."""
    extra = ["2025-SB-1", "2025-SB-42", "2026-HB-6376"]
    in_session(conn)
    first = run(conn, routes(FEED_BILLS, listed=[*FEED_BILLS, *extra]), store, NOW)
    assert_silent_backfill(conn, first)
    assert first.counts["changed"] == 14 + 3
    cur = conn.cursor()
    cur.execute(
        "select k.source_key from core.bill_source_ids k join core.bills b on b.id = k.bill_id"
        " where k.source = %s and b.base_number in (1, 42, 6376) order by 1",
        (SOURCE,),
    )
    assert [r[0] for r in cur.fetchall()] == sorted(extra)
    conn.commit()
    for identifier, versions in (("SB 1", 2), ("SB 42", 1), ("HB 6376", 1)):
        assert count(conn, "select count(*) from core.bills where identifier = %s", identifier) == 1
        assert (
            count(
                conn,
                "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
                " where b.identifier = %s",
                identifier,
            )
            == versions
        )
    # The feed names the three bills, with their padded links: the same payloads, no writes.
    http = routes(FEED_BILLS, built="Thu, 26 Nov 2026 20:01:00 GMT", listed=[*FEED_BILLS, *extra])
    rebuilt = feed("Thu, 26 Nov 2026 20:01:00 GMT")
    padded = ["2025-SB-0001", "2025-SB-0042", "2026-HB-6376"]
    http.routes[FEED_URL] = Recorded(
        with_items(rebuilt.body, padded),
        "text/xml",
        etag=rebuilt.etag,
        last_modified=rebuilt.last_modified,
    )
    again = run(conn, http, store, NOW + timedelta(minutes=2))
    assert_idempotent(conn, again)
    assert again.counts["unchanged"] == 14 + 3 and again.counts["changed"] == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", MI) == 17


def test_out_of_session_the_runner_reads_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    http = routes(FEED_BILLS)
    assert_silent_backfill(conn, run(conn, http, store, NOW))  # no dated session: out of session
    assert run_live(conn, http, store, now=NOW + timedelta(minutes=2)) is None
    daily = run(conn, http, store, NOW + timedelta(days=1))
    assert_idempotent(conn, daily)
    # The daily run reads the feed (a 304) and sweeps: the listings, and nothing new to read.
    assert daily.counts["requests"] == 1 + 2 and daily.counts["sweep_bills"] == 0
