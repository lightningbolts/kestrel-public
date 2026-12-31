"""California lobbying (K-995, decision 0885), from the recorded fixtures only (AGENTS.md rule 14):
`k995_record.py` cut three members of the CAL-ACCESS zip to a few employers, 2024 to 2026."""

from __future__ import annotations

import gzip
import hashlib
import http.server
import io
import itertools
import json
import re
import threading
import tracemalloc
import urllib.error
import uuid
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import keepalive
from kestrel_ingest.backfill.rawstore import DirStore, R2Store, object_key
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, live
from kestrel_ingest.lobbying.states import california as ca
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_bill, add_session, contents, one, query, versions

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "states" / "ca"
TODAY = date(2026, 12, 23)
FILES = {ca.COVERS: "covers", ca.PAYMENTS: "payments", ca.SUMMARY: "summary"}
JID = ca.California().jurisdiction
GOOGLE, WSPA, SYCAMORE = "1265187", "E24747", "1467991"

Rows = list[dict[str, str]]


def fixture(name: str) -> tuple[list[str], Rows]:
    text = gzip.decompress((FIXTURES / f"{name}.tsv.gz").read_bytes()).decode()
    head, *rows = [line.split("\t") for line in text.split("\r\n") if line]
    return head, [dict(zip(head, r, strict=True)) for r in rows]


class Site:
    """The zip, served by byte range as the real server does: 206, 304 to its own ETag, and 412 to a
    range asked of another version."""

    def __init__(self) -> None:
        self.tables = {member: fixture(name) for member, name in FILES.items()}
        self.asked: list[str] = []
        self.version = 0
        self.eol = "\r\n"
        self.modified: str | None = "Wed, 23 Dec 2026 09:53:17 GMT"
        self.publish()

    def publish(self) -> None:
        """Write the tables out as a new version of the file."""
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as book:
            book.writestr("CalAccess/DATA/RCPT_CD.TSV", b"campaign finance, never asked for " * 999)
            for member, (head, rows) in self.tables.items():
                # A cell set to None is left out, so its row is short.
                lines = [head, *([r[c] for c in head if r[c] is not None] for r in rows)]
                stamped = zipfile.ZipInfo(member)  # a fixed date: the same rows are the same bytes
                stamped.compress_type = zipfile.ZIP_DEFLATED
                book.writestr(stamped, "".join("\t".join(x) + self.eol for x in lines))
        self.body = out.getvalue()
        self.version += 1

    @property
    def etag(self) -> str:
        return f'"v{self.version}"'

    def edit(self, member: str, change: Callable[[Rows], None]) -> None:
        change(self.tables[member][1])
        self.publish()

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None,
        accept_gzip: bool = False, headers: Mapping[str, str] | None = None,
        max_bytes: int | None = None,
    ) -> Response:  # fmt: skip
        assert url == ca.URL and headers is not None and max_bytes
        assert headers["Accept-Encoding"] == "identity"
        span = headers["Range"].removeprefix("bytes=")
        self.asked.append(span)
        if etag == self.etag:
            return Response(url, 304, None, b"", etag)
        if headers.get("If-Match", self.etag) != self.etag:
            return Response(url, 412, "text/xml", b"<Error/>")
        first, last = span.split("-")
        body = self.body[int(first) : int(last) + 1] if first else self.body[-int(last) :]
        return Response(url, 206, "application/x-zip-compressed", body, self.etag, self.modified)


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    owner = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    owner.cursor().execute(
        "truncate core.lobby_reports, core.lobby_bill_links, core.lobby_sources,"
        " core.lobby_org_periods, core.lobby_filer_periods, core.lobby_jurisdiction_periods cascade"
    )
    owner.commit()
    owner.close()
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_state(c, "ca")
        add_session(c, JID, "20232024", "regular", date(2024, 1, 3))
        add_session(c, JID, "20252026", "regular", date(2024, 12, 2))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def load(conn: Any, store: DirStore, site: Any, today: date = TODAY) -> Any:
    run = base.run_state(conn, site, store, ca.California(), today)
    assert not run.errors, run.errors
    return run


def refused(conn: Any, store: DirStore, site: Any, words: str) -> None:
    before = versions(conn)
    run = base.run_state(conn, site, store, ca.California(), TODAY)
    assert [e["where"] for e in run.errors] == ["2024", "2025", "2026"]
    assert all(words in e["message"] for e in run.errors), run.errors
    assert versions(conn) == before


def paid(conn: Any, client: str, quarter: str) -> dict[str, tuple[Decimal | None, Decimal | None]]:
    prefix = f"ca:{quarter}:{client}:"
    return {
        key.removeprefix(prefix): (compensation, expenses)
        for key, compensation, expenses in query(
            conn,
            "select source_key, compensation, expenses from core.lobby_reports"
            " where starts_with(source_key, %s) and removed_at is null",
            prefix,
        )
    }


# --- the zip ----------------------------------------------------------------------------------


def test_the_published_directory_is_read() -> None:
    """The real file's directory, with its 64-bit end record and two members over 4 GB."""
    tail = gzip.decompress((FIXTURES / "directory.bin.gz").read_bytes())
    entries = ca.directory(tail)
    assert set(entries) == set(ca.MEMBERS)
    for e in entries.values():
        assert e.packed < e.end - e.start < e.packed + 200 and e.size > e.packed
    for broken, words in (
        (tail[:-1], "end record"),
        (tail[100:], "not in the bytes read"),
        (tail[:46] + b"X" + tail[47:], ""),
        (b"", "end record is missing"),
    ):
        if words:
            with pytest.raises(base.SourceError, match=words):
                ca.directory(broken)
    with pytest.raises(base.SourceError, match="has no"):
        ca.directory(tail.replace(b"LPAY_CD", b"LPAY_XX"))


def test_a_member_is_whole_or_refused() -> None:
    site = Site()
    entry = ca.directory(site.body)[ca.PAYMENTS]
    body = site.body[entry.start : entry.end]
    assert len(list(ca.lines(entry, body))) == 1 + len(site.tables[ca.PAYMENTS][1])
    middle = 30 + len(entry.name) + entry.packed // 2
    flipped = body[:middle] + bytes([body[middle] ^ 0xFF]) + body[middle + 1 :]
    for broken in (body[:-10], flipped, b"<Error/>" + body, body[:20]):
        with pytest.raises(base.SourceError):
            list(ca.lines(entry, broken))
    with pytest.raises(base.SourceError, match="another member"):
        list(ca.lines(entry._replace(name=ca.COVERS), body))
    with pytest.raises(base.SourceError, match="checksum"):
        list(ca.lines(entry._replace(crc=1), body))


def test_an_answer_over_the_cap_is_not_kept() -> None:
    """A server that ignores the Range header would send all 1.6 GB."""

    class Whole(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", "5000")
            self.end_headers()
            self.wfile.write(b"x" * 5000)

        def log_message(self, *_: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Whole)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        pool, url = keepalive.Pool(), f"http://127.0.0.1:{server.server_port}/"
        assert len(pool.request("GET", url, max_bytes=5000).body) == 5000
        assert len(pool.request("GET", url).body) == 5000
        with pytest.raises(urllib.error.URLError, match="over 4999 bytes"):
            pool.request("GET", url, max_bytes=4999)
        pool.close()
    finally:
        server.shutdown()
        server.server_close()


# --- dates, names and bills -------------------------------------------------------------------


def test_a_report_with_a_mistyped_date_keeps_its_quarter() -> None:
    def q(start: str, end: str, filed: str) -> Any:
        return ca.quarter(*(ca.day(f"{d} 12:00:00 AM") for d in (start, end, filed)))

    assert q("7/1/2025", "9/30/2025", "10/30/2025") == (2025, 3)
    assert q("6/1/2025", "9/30/2025", "10/30/2025") == (2025, 3)
    assert q("1/1/2017", "3/31/2107", "4/24/2017") == (2017, 1)
    assert q("4/1/2018", "7/26/2018", "7/31/2018") == (2018, 2)
    assert q("1/1/2022", "4/4/2022", "4/4/2022") == (2022, 1)
    assert q("1/1/2025", "12/31/2025", "1/30/2026") == (2025, 4)
    assert q("10/1/2022", "12/31/2023", "8/21/2023") == (2022, 4)
    assert q("7/1/2018", "10/31/2018", "12/17/2019") == (2018, 3)
    assert q("", "", "4/24/2017") is None
    assert ca.bounds((2025, 4)) == (date(2025, 10, 1), date(2025, 12, 31))
    assert ca.bounds((2024, 1)) == (date(2024, 1, 1), date(2024, 3, 31))


def test_names_written_last_word_first_are_turned_round() -> None:
    assert ca.name_of("CORONADO; CITY OF") == "CITY OF CORONADO"
    assert ca.name_of("COMPTON, CITY OF") == "CITY OF COMPTON"
    assert ca.name_of("RECYCLING PARTNERSHIP; THE") == "THE RECYCLING PARTNERSHIP"
    assert ca.name_of("Polen Capital Management, LLC") == "Polen Capital Management, LLC"


@pytest.mark.parametrize(
    ("text", "want", "unsure"),
    [
        ("AB 123, SB 45, 1021", "AB123 SB45 SB1021", 0),
        ("ABs 3176, 3253; Department of Consumer Affairs", "AB3176 AB3253", 0),
        ("AB's 85, 324; SB’s 266 and 310", "AB85 AB324 SB266 SB310", 0),
        ("AB56,AB1054;SB-772 A.B. 9; Senate Bills 7 & 8", "AB56 AB1054 SB772 AB9 SB7 SB8", 0),
        ("ACA 13, SCR 9, AJR 7, SBX1 2, ABx1-3", "ACA13 SCR9 AJR7 SBX12 ABX13", 0),
        ("Prop 68; R.18-12-005; FY 2025; 415 L Street; SBA 504", "", 0),
        # A law being carried out is not a bill before the Legislature.
        ("CalRecycle re SB 54 implementation; AB 9", "AB9", 1),
        ("Implementation of SB 253, SB 261", "", 2),
        ("AB 793 and SB 54 implementation", "", 2),
        ("SB 253 (Wiener, 2023); AB 5 (2025)", "AB5", 1),
        # The federal H.R. 1, and State Route 37.
        ("HR 1, SR 37", "", 2),
        # Beside such a type a sure one stays sure; numbers listed under it do not.
        ("HR 1, AB 123", "AB123", 1),
        ("HR 1 and SB 45; SR 37, AB 9", "SB45 AB9", 2),
        ("HR 1, 123, AB 5", "AB5", 2),
        ("Implementation of HR 1, AB 123", "", 2),
        ("AB 12, 2025 budget", "AB12", 0),
        ("AB 12, 2025; AB 14", "AB12 AB14", 1),
        ("AB 12, 3 amendments", "AB12", 0),
        ("AB 12, AB 10…", "AB12", 1),
    ],
)
def test_only_certain_bills_are_read(text: str, want: str, unsure: int) -> None:
    found, left = ca.bills(text, 2025)
    assert " ".join(f"{kind}{number}" for _, kind, number in found) == want and left == unsure
    for session, kind, _ in found:
        assert session == ("20252026 Special Session 1" if "X1" in kind else "20252026")


def test_a_session_covers_two_years_and_a_cut_text_says_so() -> None:
    assert [ca.session_of(y) for y in (2023, 2024, 2025)] == ["20232024", "20232024", "20252026"]
    assert ca.activity("AB 1071, AB 10", 14) == "AB 1071, AB 10…"
    assert ca.activity("AB 1071, AB 10 ", 14) == "AB 1071, AB 10"
    assert ca.activity("AB 1 a.b@example.gov (916) 555-0100", 200) == "AB 1 [contact] [contact]"


# --- the load ---------------------------------------------------------------------------------


def test_each_quarter_is_the_employers_own_report(conn: Any, store: DirStore) -> None:
    run = load(conn, store, Site())
    assert run.kind == "backfill" and run.counts["reports_added"] > 250
    # Every line of the form: own lobbyists, other payments and one row for each firm.
    spent = paid(conn, WSPA, "2025q1")
    assert spent["own"] == (Decimal("119342.80"), Decimal("3130143.91"))
    assert spent["F00743"] == (Decimal("38397.00"), None)
    assert sum((c or 0) + (e or 0) for c, e in spent.values()) == Decimal("3471879.71")
    # A firm listed again for each earlier quarter is paid this quarter's sum, once.
    assert paid(conn, SYCAMORE, "2025q3") == {"1382165": (Decimal("257953.46"), None)}
    # Filed twice: the newest that gives an amount.
    assert paid(conn, "C25914", "2025q1") == {"1348782": (Decimal("13500.00"), None)}
    # A person's firm is matched by both names, and a firm beside its contact's name by its own.
    assert paid(conn, "1467106", "2025q3")["F00799"][0] == Decimal("37575.00")
    row = query(
        conn,
        "select filer_key, client_state_id, period_start, period_end, own_funds, passed_through,"
        " lobbyist_name from core.lobby_reports where source_key = 'ca:2025q3:1265187:F00409'",
    )
    assert row == [["ca-F00409", GOOGLE, date(2025, 7, 1), date(2025, 9, 30), False, False,
                    "KP PUBLIC AFFAIRS"]]  # fmt: skip
    # One organization per filer, whatever the spelling of a quarter.
    assert one(
        conn, "select max(n) from (select count(distinct org_id) as n from core.lobby_reports"
        " group by client_state_id) x",
    ) == 1  # fmt: skip
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_the_rows_add_up_to_the_forms_own_totals(conn: Any, store: DirStore) -> None:
    """Each current report's stated total, by employer and quarter, from the fixture itself."""
    site = Site()
    load(conn, store, site)
    covers = [r for r in site.tables[ca.COVERS][1] if r["FORM_TYPE"] in ("F635", "F645")]
    newest = Counter({r["FILING_ID"]: 0 for r in covers})
    for r in covers:
        newest[r["FILING_ID"]] = max(newest[r["FILING_ID"]], int(r["AMEND_ID"]))
    stated = {
        r["FILING_ID"]: Decimal(r["AMOUNT_A"] or 0) for r in site.tables[ca.SUMMARY][1]
        if r["LINE_ITEM"] in ("ABCD", "AB") and int(r["AMEND_ID"]) == newest[r["FILING_ID"]]
    }  # fmt: skip
    rows = {
        (key.split(":")[2], key.split(":")[1]): total
        for key, total in query(
            conn,
            "select split_part(source_key, ':', 1) || ':' || split_part(source_key, ':', 2) || ':'"
            " || split_part(source_key, ':', 3), sum(coalesce(compensation, 0)"
            " + coalesce(expenses, 0)) from core.lobby_reports group by 1",
        )
    }
    checked = 0
    for r in covers:
        total = stated.get(r["FILING_ID"], Decimal(0))
        q = ca.quarter(*(ca.day(r[c]) for c in ("FROM_DATE", "THRU_DATE", "RPT_DATE")))
        if int(r["AMEND_ID"]) == newest[r["FILING_ID"]] and total and q:
            if abs(rows[r["FILER_ID"], f"{q[0]}q{q[1]}"] - total) <= 5:
                checked += 1
    assert checked > 90  # the rest state 0 over lines that are not, or were filed again


def test_an_amendment_replaces_the_whole_report(conn: Any, store: DirStore) -> None:
    site = Site()
    load(conn, store, site)
    before = paid(conn, GOOGLE, "2025q2")
    (cover,) = [r for r in site.tables[ca.COVERS][1] if r["FILING_ID"] == "3070427"]
    number = str(int(cover["AMEND_ID"]) + 1)

    def amended(member: str, change: Callable[[dict[str, str]], dict[str, str] | None]) -> None:
        rows = site.tables[member][1]
        new = [change({**r, "AMEND_ID": number}) for r in rows if r["FILING_ID"] == "3070427"]
        rows.extend(r for r in new if r)

    amended(ca.COVERS, lambda r: r)
    # One of its two firms is gone, and the other was paid less.
    amended(
        ca.PAYMENTS, lambda r: {**r, "PER_TOTAL": "100000"} if "KP" in r["EMPLR_NAML"] else None
    )
    sums = {"A": "0", "B": "100000", "C": "0", "D": "5", "ABCD": "100005"}
    amended(ca.SUMMARY, lambda r: {**r, "AMOUNT_A": sums.get(r["LINE_ITEM"], "0")})
    site.publish()
    run = load(conn, store, site)
    assert run.kind == "live"
    assert paid(conn, GOOGLE, "2025q2") == {
        "F00409": (Decimal("100000.00"), None), "own": (Decimal(0), Decimal("5.00")),
    } != before  # fmt: skip
    assert run.counts["reports_removed"] == 1 and run.counts["reports_changed"] == 2
    assert run.counts["reports_added"] == 0


def test_a_firm_list_that_does_not_add_up_gives_no_firm_an_amount(
    conn: Any, store: DirStore
) -> None:
    site = Site()

    def change(rows: Rows) -> None:
        (line,) = [r for r in rows if r["FILING_ID"] == "3070427" and "KP" in r["EMPLR_NAML"]]
        line["PER_TOTAL"] = "1"

    site.edit(ca.PAYMENTS, change)
    load(conn, store, site)
    spent = paid(conn, GOOGLE, "2025q2")
    assert spent["F00409"] == spent["1437630"] == (None, None)
    assert spent["own"] == (Decimal(0), Decimal("480258.55"))  # the form's own total


def test_a_second_run_writes_nothing(conn: Any, store: DirStore) -> None:
    site = Site()
    load(conn, store, site)
    before = versions(conn)
    cursor = query(conn, "select xmin::text from ingest.cursors where adapter = 'ca-sos-lobby'")
    raws = one(conn, "select count(*) from ingest.raw_objects")
    site.asked.clear()
    run = load(conn, store, site)
    assert site.asked == [f"-{ca.TAIL}"] and run.counts["slices_unchanged"] == 3
    assert versions(conn) == before
    assert one(conn, "select count(*) from ingest.raw_objects") == raws
    assert cursor == query(
        conn, "select xmin::text from ingest.cursors where adapter = 'ca-sos-lobby'"
    )


def test_an_unchanged_member_is_not_read_again(conn: Any, store: DirStore) -> None:
    site = Site()
    load(conn, store, site)
    before = versions(conn)
    site.publish()  # a new file of the same members
    site.asked.clear()
    run = load(conn, store, site)
    assert len(site.asked) == 1 and run.counts["slices_unchanged"] == 3
    assert versions(conn) == before

    def raise_(rows: Rows) -> None:
        for r in rows:
            if r["FILING_ID"] == "3070427" and r["LINE_ITEM"] == "D":
                r["AMOUNT_A"] = "264259.55"

    site.edit(ca.SUMMARY, raise_)
    site.asked.clear()
    run = load(conn, store, site)
    assert len(site.asked) == 2 and run.counts["members_unchanged"] == 2
    assert run.counts["reports_changed"] == 1 and run.counts["reports_added"] == 0
    assert run.counts["slices_unchanged"] == 2  # 2024 and 2026 came out the same
    assert paid(conn, GOOGLE, "2025q2")["own"] == (Decimal(0), Decimal("264259.55"))


def test_a_raw_object_that_is_gone_is_fetched_again(conn: Any, tmp_path: Path) -> None:
    site = Site()
    load(conn, DirStore(tmp_path / "one"), site)
    site.edit(ca.SUMMARY, lambda rows: rows.pop() and None)
    site.asked.clear()
    load(conn, DirStore(tmp_path / "two"), site)
    assert len(site.asked) == 4


def test_a_new_reading_of_the_same_file_is_not_skipped(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site()
    load(conn, store, site)
    monkeypatch.setattr(ca, "VERSION", "ca-next")
    site.asked.clear()
    run = load(conn, store, site)
    assert len(site.asked) == 1 and run.counts["members_unchanged"] == 3
    assert run.counts["reports_unchanged"] > 250


# --- answers that cannot be used --------------------------------------------------------------


class Broken(Site):
    """The real answers, but for the member ranges (after the directory's)."""

    def __init__(self, answer: Callable[[Broken, Response], Response]) -> None:
        super().__init__()
        self.answer = answer

    def get(self, url: str, **how: Any) -> Response:
        good = super().get(url, **how)
        return self.answer(self, good) if len(self.asked) > 1 else good


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        (lambda s, r: Response(r.url, 206, None, r.body[:-1000], r.etag), "not the range asked"),
        (lambda s, r: Response(r.url, 200, None, s.body, r.etag), "HTTP 200 for a byte range"),
        (lambda s, r: Response(r.url, 403, None, b"<html>", None), "HTTP 403"),
        (lambda s, r: Response(r.url, 206, None, r.body, '"other"'), "not the range asked"),
        (lambda s, r: Response(r.url, 206, None, bytes(len(r.body)), r.etag), "not a zip member"),
    ],
    ids=["cut", "whole-file", "refused", "another-version", "other-bytes"],
)
def test_a_range_that_is_not_the_one_asked_for_changes_nothing(
    conn: Any, store: DirStore, answer: Any, words: str
) -> None:
    load(conn, store, Site())
    site = Broken(answer)
    site.edit(ca.COVERS, lambda rows: rows.pop() and None)
    refused(conn, store, site, words)
    assert len(site.asked) == 2  # one failure, not one for each year
    site.answer = lambda _, r: r
    load(conn, store, site)


def test_a_report_filed_early_waits_for_its_quarter_to_end(conn: Any, store: DirStore) -> None:
    newest = "select count(*) from core.lobby_reports where period_start = '2026-07-01'"
    site = Site()
    run = load(conn, store, site, date(2026, 9, 30))
    assert run.counts["reports_early"] > 0 and query(conn, newest) == [[0]]
    asked = len(site.asked)
    # The same file the next day: only its directory is asked for again.
    run = load(conn, store, site, date(2026, 10, 1))
    assert len(site.asked) == asked + 1 and run.counts["members_unchanged"] == 3
    assert not run.counts["reports_early"] and query(conn, newest)[0][0] > 0
    assert not run.counts["reports_changed"] and not run.counts["reports_removed"]


def test_a_file_replaced_between_two_ranges_changes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, Site())

    class Moves(Site):
        def get(self, url: str, **how: Any) -> Response:
            if len(self.asked) == 2:
                self.edit(ca.PAYMENTS, lambda rows: rows.pop() and None)
            return super().get(url, **how)

    site = Moves()
    site.edit(ca.COVERS, lambda rows: rows.pop() and None)
    site.edit(ca.PAYMENTS, lambda rows: rows.pop() and None)
    refused(conn, store, site, "changed while it was being read")
    assert len(site.asked) == 3  # the directory, the covers, then the refused payments
    load(conn, store, site)


def test_a_file_that_lost_a_member_or_a_column_changes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, Site())
    site = Site()
    head = site.tables[ca.SUMMARY][0]
    site.tables[ca.SUMMARY] = (
        [c if c != "AMOUNT_A" else "AMOUNT" for c in head],
        [{**r, "AMOUNT": r["AMOUNT_A"]} for r in site.tables[ca.SUMMARY][1]],
    )
    site.publish()
    refused(conn, store, site, "no column AMOUNT_A")
    del site.tables[ca.SUMMARY]
    site.publish()
    refused(conn, store, site, "the zip has no")


def test_a_file_that_lost_most_reports_waits_for_the_option(conn: Any, store: DirStore) -> None:
    load(conn, store, Site())
    site = Site()
    site.edit(ca.COVERS, lambda rows: rows.__delitem__(slice(len(rows) // 4, None)))
    before = versions(conn)
    run = base.run_state(conn, site, store, ca.California(), TODAY)
    assert run.errors and versions(conn) == before


# --- privacy ----------------------------------------------------------------------------------


def test_no_contact_detail_and_no_private_person_is_stored(conn: Any, store: DirStore) -> None:
    site = Site()

    def person(rows: Rows) -> None:
        for r in rows:
            if r["FILER_ID"] == SYCAMORE:
                r["FILER_NAML"], r["FILER_NAMF"] = "Quillfeather", "Ada"

    site.edit(ca.COVERS, person)
    run = load(conn, store, site)
    assert run.counts["reports_by_people"] > 0
    stored = json.dumps(
        query(conn, "select to_jsonb(r) from core.lobby_reports r")
        + query(conn, "select to_jsonb(o) from core.orgs o"),
        default=str,
    )
    assert "REDACTED" not in stored and "Quillfeather" not in stored
    assert not re.search(r"[\w.]+@[\w-]+\.\w|\(\d{3}\)\s?\d{3}", stored)
    for name in FILES.values():  # and none in the fixtures
        head, rows = fixture(name)
        private = [c for c in head if re.search(r"CITY|_ST$|ZIP|PHON|SIG_N|PRN_N|SIG_LOC", c)]
        assert all(r[c].strip() in ("", "REDACTED") for r in rows for c in private)


# --- bills and the rollup ---------------------------------------------------------------------


def test_bills_link_by_the_reports_session_and_state_no_position(
    conn: Any, store: DirStore
) -> None:
    site = Site()
    load(conn, store, site)
    (number, kind, session), *_ = query(
        conn,
        "select (p->>'number')::int, p->>'type', p->>'session' from core.lobby_reports r,"
        " jsonb_array_elements(r.positions) p where r.client_name_raw = 'MARCH OF DIMES'"
        " and r.period_start = '2025-04-01' and p->>'session' = '20252026' order by 1",
    )
    now = add_bill(conn, JID, session, kind, number)
    add_bill(conn, JID, "20232024", kind, number)  # the same number, another bill
    run = load(conn, store, site)
    assert run.counts["bill_refs"] > run.counts["bill_refs_matched"] > 0
    links = query(conn, "select bill_id::text, period_start from core.lobby_bill_links")
    assert (now, date(2025, 4, 1)) in {(b, d) for b, d in links}
    assert {b for b, d in links if d.year == 2025} == {now}
    assert query(
        conn, "select distinct k from core.lobby_reports r, jsonb_array_elements(r.positions) p,"
        " jsonb_object_keys(p) k order by 1",
    ) == [["number"], ["session"], ["type"]]  # fmt: skip
    # The text the bills were read from is kept as written.
    assert one(
        conn, "select count(*) from core.lobby_reports where positions <> '[]'"
        " and bills_as_written = '{}'",
    ) == 0  # fmt: skip
    rollups.register(conn, JID, "ca-sos-lobby")
    rollups.refresh(conn)
    assert query(conn, "select distinct positions from core.lobby_org_bills") == [[[]]]
    assert query(
        conn,
        "select count(*) from core.lobby_filer_summaries, jsonb_array_elements(bills) b"
        " where b ? 'positions'",
    ) == [[0]]


def test_the_rollup_totals_california_and_changes_no_other_place(
    conn: Any, store: DirStore
) -> None:
    from test_k959_state_lobbying import CO, co
    from test_k959_state_lobbying import Site as Recorded

    ensure_state(conn, "co")
    for year in (2022, 2023, 2024, 2025, 2026):
        add_session(conn, CO().jurisdiction, f"{year}A", "regular", date(year, 1, 10))
    conn.commit()
    colorado = co()
    assert not base.run_state(conn, Recorded("co"), store, colorado, TODAY).errors
    rollups.register(conn, colorado.jurisdiction, colorado.source)
    rollups.refresh(conn)

    def others() -> list[Any]:
        return [
            query(conn, f"select to_jsonb(t)::text from core.{table} t"
                        " where jurisdiction_id <> %s order by 1", JID)
            for table in ("lobby_org_periods", "lobby_filer_periods", "lobby_jurisdiction_periods")
        ]  # fmt: skip

    before = others()
    assert all(before)
    load(conn, store, Site())
    rollups.register(conn, JID, "ca-sos-lobby")
    rollups.refresh(conn)
    assert others() == before
    totals = query(
        conn, "select extract(year from period_start)::int, spend, reports, spend_low"
        " from core.lobby_jurisdiction_periods where jurisdiction_id = %s order by 1", JID,
    )  # fmt: skip
    want = query(
        conn, "select extract(year from period_start)::int, sum(coalesce(compensation, 0)"
        " + coalesce(expenses, 0)), count(*), null::numeric from core.lobby_reports"
        " where jurisdiction_id = %s group by 1 order by 1", JID,
    )  # fmt: skip
    assert totals == want and [t[0] for t in totals] == [2024, 2025, 2026]


def test_a_stopped_load_ends_as_a_whole_one(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Killed(BaseException):
        pass

    def stop(cur: Any, jurisdiction: str) -> dict[str, int]:
        raise Killed

    real = base.link_bills
    monkeypatch.setattr(base, "link_bills", stop)
    site = Site()
    with pytest.raises(Killed):
        base.run_state(conn, site, store, ca.California(), TODAY)
    monkeypatch.setattr(base, "link_bills", real)
    site.asked.clear()
    run = load(conn, store, site)
    assert run.counts["reports_added"] == 0 and len(site.asked) >= 1
    after = contents(conn)
    load(conn, store, site)
    assert contents(conn) == after


# --- the review of 2026-12-23: each of these failed on the code before it -----------------------

ETS, FIRM = "C25914", "1348782"


def lines_of(site: Site, member: str, filing: str, **more: str) -> Rows:
    return [
        r for r in site.tables[member][1]
        if r["FILING_ID"] == filing and all(r[k] == v for k, v in more.items())
    ]  # fmt: skip


def spend(conn: Any) -> Any:
    return query(conn, "select count(*), sum(coalesce(compensation, 0) + coalesce(expenses, 0))"
                       " from core.lobby_reports where removed_at is null")  # fmt: skip


@pytest.mark.parametrize("member", ca.MEMBERS)
@pytest.mark.parametrize("place", ["first", "last"])
def test_a_column_is_found_wherever_it_stands(
    conn: Any, store: DirStore, member: str, place: str
) -> None:
    load(conn, store, Site())
    before, rows = spend(conn), contents(conn)
    site = Site()
    head, body = site.tables[member]
    rest = [c for c in head if c != "FORM_TYPE"]
    order = ["FORM_TYPE", *rest] if place == "first" else [*reversed(rest), "FORM_TYPE"]
    site.tables[member] = (order, body)
    site.publish()
    run = load(conn, store, site)
    assert spend(conn) == before and contents(conn) == rows
    assert not run.counts["reports_changed"] and not run.counts["reports_removed"]


def test_a_tab_typed_in_a_text_loses_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, Site())
    before = spend(conn)
    site = Site()
    (cover,) = lines_of(site, ca.COVERS, "2907342", AMEND_ID="1")
    cover["LBY_ACTVTY"] = "AB 1\t\tAB 2"
    (line,) = lines_of(site, ca.PAYMENTS, "2907342", AMEND_ID="1")
    line["LBY_ACTVTY"] = "None\t"
    site.publish()
    run = load(conn, store, site)
    assert run.counts["rows_mended"] == 2 and not run.counts["reports_unread"]
    assert spend(conn) == before
    assert paid(conn, ETS, "2024q1") == {FIRM: (Decimal("24000.00"), None)}


@pytest.mark.parametrize("newest_first", [False, True])
def test_an_unreadable_amendment_never_brings_back_the_older_money(
    conn: Any, store: DirStore, newest_first: bool
) -> None:
    load(conn, store, Site())
    stored = paid(conn, ETS, "2024q1")
    assert stored == {FIRM: (Decimal("24000.00"), None)}
    site = Site()
    (cover,) = lines_of(site, ca.COVERS, "2907342", AMEND_ID="1")
    cover["RCPCMTE_ID"] = None  # type: ignore[assignment]
    if newest_first:
        rows = site.tables[ca.COVERS][1]
        rows.sort(key=lambda r: r is not cover)
    # Another report of the same year still changes: one bad line does not hold up a year.
    (other,) = lines_of(site, ca.SUMMARY, "3070427", LINE_ITEM="D")
    other["AMOUNT_A"] = "264259.55"
    site.publish()
    run = load(conn, store, site)
    assert run.counts["reports_unread"] == 1 and run.counts["reports_kept"] == 1
    assert paid(conn, ETS, "2024q1") == stored
    assert paid(conn, GOOGLE, "2025q2")["own"] == (Decimal(0), Decimal("264259.55"))
    before = versions(conn)
    load(conn, store, site)
    assert versions(conn) == before


def test_an_unreadable_report_is_not_loaded_from_its_older_amendment(
    conn: Any, store: DirStore
) -> None:
    site = Site()
    (cover,) = lines_of(site, ca.COVERS, "2907342", AMEND_ID="1")
    cover["RCPCMTE_ID"] = None  # type: ignore[assignment]
    site.publish()
    run = load(conn, store, site)
    assert run.counts["reports_unread"] == 1 and paid(conn, ETS, "2024q1") == {}


def test_a_line_that_does_not_say_whose_it_is_removes_no_report(conn: Any, store: DirStore) -> None:
    load(conn, store, Site())
    site = Site()
    (cover,) = lines_of(site, ca.COVERS, "3070427")
    cover["FILING_ID"] = "?"
    site.publish()
    stored = paid(conn, GOOGLE, "2025q2")
    run = load(conn, store, site)
    assert stored and paid(conn, GOOGLE, "2025q2") == stored
    assert run.counts["lines_unread"] == 1 and run.counts["reports_kept"] == len(stored)


def test_an_unreadable_payment_keeps_the_stored_report(conn: Any, store: DirStore) -> None:
    load(conn, store, Site())
    stored = paid(conn, GOOGLE, "2025q2")
    site = Site()
    line = lines_of(site, ca.PAYMENTS, "3070427")[0]
    line["EMPLR_ID"] = None  # type: ignore[assignment]
    site.publish()
    run = load(conn, store, site)
    assert run.counts["reports_unread"] == 1 and paid(conn, GOOGLE, "2025q2") == stored


def test_a_stated_zero_and_an_absent_line_are_told_apart(conn: Any, store: DirStore) -> None:
    """Filing 2996562 states 0 paid to firms and lists one as paid 27,000."""
    versions_served = itertools.count(10)

    def after(says: str | None, stated: str | None = "0") -> Any:
        site = Site()
        rows = site.tables[ca.PAYMENTS][1]
        told = [r for r in rows if r["FORM_TYPE"] == "F625P2" and "EDUCATIONAL" in r["EMPLR_NAML"]]
        assert told
        for r in told:
            if says is None:
                rows.remove(r)
            else:
                r["PER_TOTAL"] = says
        for r in lines_of(site, ca.SUMMARY, "2996562", LINE_ITEM="B"):
            if stated is None:
                site.tables[ca.SUMMARY][1].remove(r)
        site.version = next(versions_served)
        site.publish()
        run = load(conn, store, site)
        return paid(conn, ETS, "2024q4").get(FIRM), run

    assert after("27000")[0] == (Decimal("27000.00"), None)  # the firm says the same
    assert after("0")[0] == (Decimal("0.00"), None)  # neither says anything was paid
    unlike, run = after("13500")  # as in the real file: paid, but not what
    assert unlike == (None, None) and run.counts["firms_unconfirmed"] >= 1
    assert after(None)[0] == (None, None)
    absent, run = after("13500", stated=None)  # nothing contradicts the list
    assert absent == (Decimal("27000.00"), None) and run.counts["reports_no_sums"] == 1


def test_a_firms_pay_entered_as_the_lobbyists_is_counted_once(conn: Any, store: DirStore) -> None:
    site = Site()
    for r in lines_of(site, ca.SUMMARY, "2996562", LINE_ITEM="A"):
        r["AMOUNT_A"] = "27000"
    site.publish()
    load(conn, store, site)
    assert paid(conn, ETS, "2024q4") == {FIRM: (Decimal("27000.00"), None)}


def test_a_report_without_its_sums_has_no_amount(conn: Any, store: DirStore) -> None:
    site = Site()
    rows = site.tables[ca.SUMMARY][1]
    rows[:] = [r for r in rows if r["FILING_ID"] != "3070427"]
    site.publish()
    run = load(conn, store, site)
    spent = paid(conn, GOOGLE, "2025q2")
    assert "own" in spent and set(spent.values()) == {(None, None)}
    assert run.counts["reports_no_sums"] == 1


@pytest.mark.parametrize("amount", ["264,258.55", "N/A", ""])
def test_an_amount_that_cannot_be_read_is_never_zero(
    conn: Any, store: DirStore, amount: str
) -> None:
    site = Site()
    (line,) = lines_of(site, ca.SUMMARY, "3070427", LINE_ITEM="D")
    line["AMOUNT_A"] = amount
    site.publish()
    run = load(conn, store, site)
    own = paid(conn, GOOGLE, "2025q2")["own"]
    assert own == (Decimal(0), None) and run.counts["amounts_unread"] == 1
    assert ca.cents(amount) is None and ca.cents(" 5.10 ") == 510 and ca.cents("0") == 0


@pytest.mark.parametrize("fault", ["no sums", "amounts", "covers"])
def test_a_file_with_many_unreadable_reports_is_refused(
    conn: Any, store: DirStore, fault: str
) -> None:
    load(conn, store, Site())
    site = Site()
    rows = site.tables[ca.COVERS if fault == "covers" else ca.SUMMARY][1]
    if fault == "no sums":
        rows[:] = rows[: len(rows) // 2]
    for r in rows:
        if fault == "amounts" and r["LINE_ITEM"] == "D":
            r["AMOUNT_A"] = "1,000.00"
        elif fault == "covers":
            r["RCPCMTE_ID"] = None  # type: ignore[assignment]
    site.publish()
    refused(conn, store, site, f"over {ca.UNREAD_MAX}: the file has changed")


def as_of(conn: Any, jurisdiction: str = JID) -> Any:
    return query(
        conn, "select s.read_at, c.xmin::text, c.updated_at from core.lobby_sources s"
        " join ingest.cursors c on c.jurisdiction_id = s.jurisdiction_id and c.adapter = %s"
        " where s.jurisdiction_id = %s", rollups.ADAPTER, jurisdiction,
    )  # fmt: skip


@pytest.mark.parametrize("abbr", ["ca", "co"])
def test_a_run_that_read_nothing_does_not_move_the_as_of_time(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch, abbr: str
) -> None:
    """Through the command itself. Colorado had the same fault: its failed years also made a
    'partial' run, whose end the pages gave as the time its reports were last read."""
    from kestrel_ingest import http as client
    from kestrel_ingest.backfill import db, rawstore
    from test_k959_state_lobbying import CO, co
    from test_k959_state_lobbying import Site as Recorded

    jid = JID if abbr == "ca" else CO().jurisdiction
    if abbr == "co":
        ensure_state(conn, "co")
        for year in (2022, 2023, 2024, 2025, 2026):
            add_session(conn, jid, f"{year}A", "regular", date(year, 1, 10))
        conn.commit()
        monkeypatch.setitem(live.STATES, "co", co)  # type: ignore[arg-type]
    site: Any = Site() if abbr == "ca" else Recorded("co")
    name = one(conn, "select current_database()")
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{name}"
    monkeypatch.setattr(db, "normalizer_url", lambda: url)
    monkeypatch.setattr(rawstore, "default_store", lambda: store)
    monkeypatch.setattr(client, "live_user_agent", lambda: "test")
    monkeypatch.setattr(client, "PoliteClient", lambda *_, **__: site)
    monkeypatch.setattr(rollups, "MIN_HOURS", 0)

    assert live.main([abbr]) == 0
    before = as_of(conn, jid)
    assert before and before[0][0] is not None

    good = site.get
    site.get = lambda url, **_: Response(url, 412, None, b"<Error/>")
    assert live.main([abbr]) == 1
    assert as_of(conn, jid) == before
    assert query(conn, "select status from ingest.runs order by id desc limit 1") == [["failed"]]

    # A 304 is a real check that the stored copy is current.
    site.get = good
    assert live.main([abbr]) == 0
    assert as_of(conn, jid)[0][0] > before[0][0]


def test_a_run_says_when_the_file_last_changed(conn: Any, store: DirStore) -> None:
    changed = "select counts->'file_changed_on' from ingest.runs order by id desc limit 1"
    site = Site()
    load(conn, store, site)
    assert query(conn, changed) == [[20261223]]
    load(conn, store, site, date(2027, 1, 10))
    run = load(conn, store, site, date(2027, 1, 11))
    assert run.counts["requests"] == 1 and query(conn, changed) == [[20261223]]  # still that day
    site.modified = None  # then the day the new ETag was first seen
    site.publish()
    load(conn, store, site, date(2027, 1, 12))
    assert query(conn, changed) == [[20270112]]


def test_a_damaged_stored_member_is_fetched_again(conn: Any, store: DirStore) -> None:
    site = Site()
    load(conn, store, site)
    before = paid(conn, GOOGLE, "2025q2")
    entry = ca.directory(site.body)[ca.SUMMARY]
    key = object_key(hashlib.sha256(site.body[entry.start : entry.end]).hexdigest())
    good = store.get(key)
    path = store._path(key)
    path.write_bytes(good[:-9] + b"corrupted")
    # Another member changed, so all three are read.
    lines_of(site, ca.COVERS, "3037954")[0]["LBY_ACTVTY"] = "SB 4321"
    site.publish()
    site.asked.clear()
    run = load(conn, store, site)
    assert len(site.asked) == 3 and run.counts["members_damaged"] == 1
    assert run.counts["reports_changed"] == 1 and paid(conn, GOOGLE, "2025q2") == before
    assert store.get(key) == good  # and the damaged copy is replaced


def test_a_damaged_object_in_r2_is_written_over() -> None:
    sent: list[tuple[str, str, bytes]] = []

    class R2:
        def _request(self, method: str, key: str, body: bytes, _: Any) -> int:
            sent.append((method, key, body))
            return 200

    from kestrel_ingest.backfill.rawstore import replace_payload

    replace_payload(R2Store(R2()), b"good")
    assert sent == [("PUT", object_key(hashlib.sha256(b"good").hexdigest()), b"good")]


def test_lines_end_in_lf_with_or_without_cr(conn: Any, store: DirStore) -> None:
    load(conn, store, Site())
    before = contents(conn)
    site = Site()
    site.eol = "\n"
    site.publish()
    load(conn, store, site)
    assert contents(conn) == before


def test_a_line_without_an_end_is_refused_at_once() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr(ca.SUMMARY, b"x" * 200_000_000)
        for name in (ca.COVERS, ca.PAYMENTS):
            book.writestr(name, b"")
    body = out.getvalue()
    entry = ca.directory(body[-ca.TAIL :])[ca.SUMMARY]
    tracemalloc.start()
    try:
        with pytest.raises(base.SourceError, match="a line is over"):
            list(ca.lines(entry, body[entry.start : entry.end]))
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()


def test_a_bill_its_firm_reports_is_not_the_organizations_own_too(
    conn: Any, store: DirStore
) -> None:
    """Employer 1366163's own report of Q1 2025 names AB 526, and so does its firm's."""

    def bills() -> dict[str, list[int]]:
        return dict(query(
            conn, "select split_part(source_key, ':', 4), bill_numbers from core.lobby_reports"
            " where starts_with(source_key, 'ca:2025q1:1366163:')",
        ))  # fmt: skip

    site = Site()
    load(conn, store, site)
    found = bills()
    assert 526 in found["1362017"] and 526 not in found["own"]
    assert one(
        conn,
        "select count(*) from core.lobby_reports o join core.lobby_reports f"
        " on f.client_state_id = o.client_state_id and f.period_start = o.period_start"
        " and f.source_key <> o.source_key where right(o.source_key, 4) = ':own'"
        " and exists (select 1 from jsonb_array_elements(o.positions) p"
        " where f.positions @> jsonb_build_array(p))",
    ) == 0  # fmt: skip
    # A bill only the organization names stays its own.
    (cover,) = lines_of(site, ca.COVERS, "3037954")
    cover["LBY_ACTVTY"] = "AB 526, SB 4321"
    site.publish()
    load(conn, store, site)
    assert bills()["own"] == [4321]


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_california_runs_weekly() -> None:
    crontab = Path(__file__).parents[3] / "infra" / "cron" / "crontab"
    (line,) = [x for x in crontab.read_text().splitlines() if "lobbying.states.live ca" in x]
    assert line.split()[:5][2:] == ["*", "*", "0"]  # on since its first load (2026-12-23)


def test_california_is_registered() -> None:
    assert live.STATES["ca"] is ca.California
