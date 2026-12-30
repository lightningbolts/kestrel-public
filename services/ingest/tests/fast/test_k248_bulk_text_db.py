"""K-248 bulk version text for Texas, Illinois and Massachusetts, against a scratch database
(decision 0323).

Each state's fixtures were recorded once from the real source: the TLC FTP listings and PDFs
(`tx_tlo_text`), the ftp.ilga.gov HTML files with their PDFs (`il_ilga_text`, the listing is the
K-154 `il_ilga/text-listing-HB`), and the General Court's API documents
(`ma_malegislature_bills`). No test calls a source (rule 14).
"""

from __future__ import annotations

import ftplib
import gzip
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.il_ilga import text as il_text
from kestrel_ingest.adapters.il_ilga.parse import IL
from kestrel_ingest.adapters.ma_malegislature import text as ma_text
from kestrel_ingest.adapters.ma_malegislature.bills import MA
from kestrel_ingest.adapters.tx_tlo import text as tx_text
from kestrel_ingest.adapters.tx_tlo.parse import HOST, TX
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import FtpClient
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.snapshot import BillSnapshot, VersionSnap
from kestrel_ingest.text.fetch import read_text, text_key
from kestrel_ingest.text.pdf_lines import extract

from fast.kit import FakeFtp, Recorded, ReplayHttp, count, run_kind

FIXTURES = Path(__file__).parent.parent / "fixtures"
TX_DIR = FIXTURES / "tx_tlo_text"
IL_DIR = FIXTURES / "il_ilga_text"
MA_DIR = FIXTURES / "ma_malegislature_bills" / "194"
UA = "Kestrel/test (+https://example.test/bot; bot@example.test)"
NOW = datetime(2026, 11, 29, 8, 0, tzinfo=UTC)

EVENTS = "select count(*) from core.bill_events"
WITH_TEXT = (
    "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
    " where b.jurisdiction_id = %s and v.text_sha256 is not null"
)
JOBS = "select count(*) from ingest.jobs where kind = 'fetch_text' and status = %s"


# --- seeding ---------------------------------------------------------------------------------


def seed(
    conn: Any,
    abbr: str,
    jurisdiction: str,
    session: tuple[str, str, str],
    bills: list[tuple[str, int, str, str | tuple[str, ...]]],
) -> dict[str, str]:
    """A state, one session, and bills each with one version at the given URL, written by a
    backfill run (no event), then a pending `fetch_text` job per version (the text
    backfill's, when the commit queued none). Returns version ids by URL."""
    ensure_state(conn, abbr)
    identifier, start, end = session
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)"
        " on conflict do nothing",
        (jurisdiction, identifier, identifier, start, end),
    )
    conn.commit()
    run_id = start_run(conn, "openstates", jurisdiction, "backfill")
    mine: set[str] = set()
    for bill_type, number, chamber, url in bills:
        urls = (url,) if isinstance(url, str) else url
        mine.update(urls)
        snap = BillSnapshot(
            source="openstates",
            source_key=f"{abbr}/{identifier}/{bill_type}{number}",
            jurisdiction_id=jurisdiction,
            session_identifier=identifier,
            bill_type=bill_type,
            base_number=number,
            identifier=f"{bill_type} {number}",
            origin_chamber_id=chamber,
            title=f"{bill_type} {number}",
            versions=tuple(
                VersionSnap(
                    source_version_key=u.rsplit("/", 1)[1],
                    version_label=f"Version {n}",
                    url=u,
                    media_type="application/pdf",
                )
                for n, u in enumerate(urls, start=1)
            ),
        )
        commit_snapshot(
            conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=None, timezone="UTC"
        )
    finish_run(conn, run_id, "succeeded", {}, [])
    cur.execute(
        "select v.id, v.url from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s",
        (jurisdiction,),
    )
    ids = {str(u): str(v) for v, u in cur.fetchall() if str(u) in mine}
    for vid in ids.values():
        cur.execute(
            "insert into ingest.jobs (kind, payload, dedupe_key) select 'fetch_text', %s, %s"
            " where not exists (select 1 from ingest.jobs where dedupe_key = %s"
            " and status in ('pending', 'running'))",
            (json.dumps({"version_id": vid}), f"fetch_text:{vid}", f"fetch_text:{vid}"),
        )
    conn.commit()
    return ids


def stored(conn: Any, store: LocalRawStore, url: str) -> str:
    cur = conn.cursor()
    cur.execute("select text_sha256 from core.bill_versions where url = %s", (url,))
    (sha,) = cur.fetchone()
    conn.commit()
    return store.get(text_key(bytes(sha))).decode("utf-8")


def raw_count(conn: Any, source: str) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", source)


def no_alerts(conn: Any) -> Callable[[], None]:
    """Rule 5: the runs after this call record no event, so no delivery can follow."""
    events = count(conn, EVENTS)

    def check() -> None:
        assert count(conn, EVENTS) == events

    return check


# --- Texas -----------------------------------------------------------------------------------


def _tx_manifest() -> dict[str, dict[str, str]]:
    manifest: dict[str, dict[str, str]] = json.loads((TX_DIR / "manifest.json").read_text())
    return manifest


def _gz(path: Path) -> bytes:
    return gzip.decompress(path.read_bytes())


@dataclass
class ListingFtp(FakeFtp):
    """FakeFtp with the server's LIST answers, recorded by path."""

    listings: dict[str, list[str]] = field(default_factory=dict)

    def retrlines(self, cmd: str, callback: Callable[[str], Any]) -> str:
        self.commands.append(cmd)
        path = cmd.partition(" ")[2]
        if path not in self.listings:
            raise ftplib.error_perm("550 The system cannot find the file specified.")
        for line in self.listings[path]:
            callback(line)
        return "226 Transfer complete."


def tx_ftp() -> ListingFtp:
    files: dict[str, tuple[bytes, str]] = {}
    listings: dict[str, list[str]] = {}
    for name, entry in _tx_manifest().items():
        body = _gz(TX_DIR / f"{name}.gz")
        if entry["kind"] == "listing":
            listings[entry["path"]] = body.decode("utf-8").splitlines()
        else:
            files[entry["path"]] = (body, "20261117124200")
    return ListingFtp(files, listings=listings)


TX_URLS = {
    "HB01200I": "https://capitol.texas.gov/tlodocs/90R/billtext/pdf/HB01200I.PDF",
    "HB01208I": "https://capitol.texas.gov/tlodocs/90R/billtext/pdf/HB01208I.PDF",
    "SB00031I": "https://capitol.texas.gov/tlodocs/90R/billtext/pdf/SB00031I.PDF",
}


@pytest.fixture
def tx(conn: Any) -> Any:
    seed(
        conn,
        "tx",
        TX,
        ("90R", "2027-01-12", "2027-05-31"),
        [
            ("HB", 1200, "tx-lower", TX_URLS["HB01200I"]),
            ("HB", 1208, "tx-lower", TX_URLS["HB01208I"]),
            ("SB", 31, "tx-upper", TX_URLS["SB00031I"]),
        ],
    )
    return conn


def tx_run(conn: Any, store: LocalRawStore, fake: ListingFtp, now: datetime) -> Any:
    session = FtpClient(UA, 0, connect=fake.connect).open(HOST)
    return tx_text.run(conn, store, session, now=now)


def test_texas_first_run_fills_every_version_from_the_ftp_site_silently(
    tx: Any, store: LocalRawStore
) -> None:
    check = no_alerts(tx)
    fake = tx_ftp()
    run_id, counts, errors = tx_run(tx, store, fake, NOW)
    assert errors == []
    assert run_kind(tx, run_id) == "backfill"
    assert counts["texts_written"] == 3 and counts["fetched"] == 3
    assert count(tx, WITH_TEXT, TX) == 3
    # The text is the fleet's own reading of the same PDF.
    pdf = _gz(TX_DIR / "HB01200I.pdf.gz")
    want = read_text(TX_URLS["HB01200I"], pdf, "application/pdf", "application/pdf").text
    assert stored(tx, store, TX_URLS["HB01200I"]) == want
    # Raw first (rule 3): every listing read and every PDF.
    assert raw_count(tx, tx_text.SOURCE) == counts["listings"] + 3
    assert count(tx, JOBS, "done") == 3 and count(tx, JOBS, "pending") == 0
    # One login; files read with RETR only, no MDTM.
    assert [c for c in fake.commands if c.startswith("MDTM")] == []
    check()


def test_texas_second_run_lists_nothing_when_nothing_is_missing(
    tx: Any, store: LocalRawStore
) -> None:
    tx_run(tx, store, tx_ftp(), NOW)
    check = no_alerts(tx)
    fake = tx_ftp()
    _, counts, errors = tx_run(tx, store, fake, NOW + timedelta(hours=1))
    assert errors == [] and counts["fetched"] == 0 and counts["listings"] == 0
    assert fake.commands == []
    check()


def test_texas_a_changed_listing_rereads_the_file_and_the_same_text_writes_nothing(
    tx: Any, store: LocalRawStore
) -> None:
    tx_run(tx, store, tx_ftp(), NOW)
    before = stored(tx, store, TX_URLS["HB01200I"])
    check = no_alerts(tx)
    fake = tx_ftp()
    group = "/bills/90R/billtext/pdf/house_bills/HB01200_HB01299"
    fake.listings[group] = [
        ln.replace("12:42PM               107114", "09:00AM               107114")
        for ln in fake.listings[group]
    ]
    # A day later, the full relist of the newest session sees HB01200I's new time.
    _, counts, errors = tx_run(tx, store, fake, NOW + timedelta(hours=25))
    assert errors == []
    assert counts["fetched"] == 1 and counts["text_kept"] == 1 and counts["texts_written"] == 0
    assert stored(tx, store, TX_URLS["HB01200I"]) == before
    # A third run with the same listing fetches nothing (rule 4).
    _, counts, _ = tx_run(tx, store, fake, NOW + timedelta(hours=50))
    assert counts["fetched"] == 0
    check()


def test_texas_a_file_of_another_bill_is_never_written(tx: Any, store: LocalRawStore) -> None:
    cur = tx.cursor()
    # A version whose URL names HB01208I on a bill that is HB 1299: rule 6 keeps it empty.
    cur.execute(
        "update core.bills set base_number = 1299"
        " where jurisdiction_id = %s and base_number = 1208",
        (TX,),
    )
    tx.commit()
    _, counts, _ = tx_run(tx, store, tx_ftp(), NOW)
    assert counts["identity_mismatch"] == 1 and counts["texts_written"] == 2
    assert count(tx, WITH_TEXT, TX) == 2


# --- Illinois --------------------------------------------------------------------------------

IL_PDF = "https://ilga.gov/documents/legislation/104/HB/PDF/"
IL_DIR_URL = "https://ftp.ilga.gov/Legislation/104/HB/"


@pytest.fixture
def il(conn: Any) -> Any:
    seed(
        conn,
        "il",
        IL,
        ("104th", "2025-01-08", "2027-01-12"),
        [
            # HB 1016 as introduced and its House Amendment 1, two versions of one bill.
            (
                "HB",
                1016,
                "il-lower",
                (IL_PDF + "10400HB1016.pdf", IL_PDF + "10400HB1016ham001.pdf"),
            ),
            ("HB", 1026, "il-lower", IL_PDF + "10400HB1026.pdf"),
        ],
    )
    return conn


def il_http() -> ReplayHttp:
    listing = gzip.decompress((FIXTURES / "il_ilga" / "text-listing-HB.html.gz").read_bytes())
    routes = {IL_DIR_URL: Recorded(listing, "text/html")}
    for name in ("10400HB1016", "10400HB1016ham001", "10400HB1026"):
        routes[IL_DIR_URL + f"{name}.htm"] = Recorded(
            (IL_DIR / f"{name}.htm").read_bytes(), "text/html"
        )
    return ReplayHttp(routes)


def test_illinois_first_run_fills_versions_with_the_pdfs_page_and_line_table(
    il: Any, store: LocalRawStore
) -> None:
    check = no_alerts(il)
    http = il_http()
    run_id, counts, errors = il_text.run(il, store, http)
    assert errors == []
    assert run_kind(il, run_id) == "backfill"
    assert counts["texts_written"] == 3 and counts["listings"] == 1
    assert count(il, WITH_TEXT, IL) == 3
    cur = il.cursor()
    cur.execute(
        "select page_count from core.bill_versions where url = %s",
        (IL_PDF + "10400HB1016.pdf",),
    )
    pdf = extract((IL_DIR / "10400HB1016.pdf").read_bytes())
    assert cur.fetchone()[0] == pdf.page_count
    il.commit()
    # The same words as the PDF's reading.
    assert stored(il, store, IL_PDF + "10400HB1016.pdf").split() == pdf.text.split()
    assert raw_count(il, il_text.SOURCE) == 4
    assert count(il, JOBS, "done") == 3
    # A second run reads the listing and fetches nothing.
    http = il_http()
    _, counts, errors = il_text.run(il, store, http)
    assert errors == [] and counts["fetched"] == 0 and http.urls == [IL_DIR_URL]
    check()


def test_illinois_skips_an_older_assembly_with_nothing_missing(
    il: Any, store: LocalRawStore
) -> None:
    il_text.run(il, store, il_http())
    # A 103rd assembly version that already has text: its directories are never listed.
    old = "https://ilga.gov/documents/legislation/103/HB/PDF/10300HB0001.pdf"
    seed(il, "il", IL, ("103rd", "2023-01-11", "2025-01-08"), [("HB", 1, "il-lower", old)])
    cur = il.cursor()
    cur.execute(
        "update core.bill_versions set text_sha256 = %s where url = %s",
        (hashlib.sha256(b"x").digest(), old),
    )
    il.commit()
    http = il_http()
    _, counts, errors = il_text.run(il, store, http)
    assert errors == [] and http.urls == [IL_DIR_URL]


# --- Massachusetts ---------------------------------------------------------------------------

MA_PDF = "https://malegislature.gov/Bills/194/"
MA_API = "https://malegislature.gov/api/GeneralCourts/194/Documents/"


@pytest.fixture
def ma(conn: Any) -> Any:
    seed(
        conn,
        "ma",
        MA,
        ("194th", "2025-01-01", "2027-01-06"),
        [
            ("H", 2465, "ma-lower", MA_PDF + "H2465.pdf"),
            ("H", 4248, "ma-lower", MA_PDF + "H4248.pdf"),
            ("S", 1436, "ma-upper", MA_PDF + "S1436.pdf"),
            ("H", 9999, "ma-lower", MA_PDF + "H9999.pdf"),
        ],
    )
    return conn


def ma_http() -> ReplayHttp:
    routes = {
        MA_API + k: Recorded(_gz(MA_DIR / f"document-{k}.json.gz"))
        for k in ("H2465", "H4248", "S1436")
    }
    # A document the API has not printed yet: no text (recorded as SD1, a docket with none).
    routes[MA_API + "H9999"] = Recorded(_gz(MA_DIR / "document-SD1.json.gz"))
    return ReplayHttp(routes)


def test_massachusetts_fills_each_bill_from_the_api_and_leaves_an_empty_one_to_the_fleet(
    ma: Any, store: LocalRawStore
) -> None:
    check = no_alerts(ma)
    http = ma_http()
    run_id, counts, errors = ma_text.run(ma, store, http, now=NOW)
    assert run_kind(ma, run_id) == "backfill"
    assert counts["texts_written"] == 3 and counts["unreadable"] == 1
    assert [e["ref"] for e in errors] == [MA_API + "H9999"]
    text = stored(ma, store, MA_PDF + "H4248.pdf")
    assert text.startswith("An Act relative to retirement savings\nWhereas, The deferred")
    assert count(ma, JOBS, "done") == 3 and count(ma, JOBS, "pending") == 1
    assert raw_count(ma, ma_text.SOURCE) == 4
    # The next run asks nothing: three have text and the empty one waits a week.
    http = ma_http()
    _, counts, _ = ma_text.run(ma, store, http, now=NOW + timedelta(hours=1))
    assert http.urls == [] and counts["fetched"] == 0
    http = ma_http()
    _, counts, _ = ma_text.run(ma, store, http, now=NOW + timedelta(days=8))
    assert http.urls == [MA_API + "H9999"]
    check()
