"""K-496: Arizona's documents through the legservice service (decision 0546).

Every fixture is a real answer, recorded 2026-12-04 (see `fixtures/az_legservice/README.md`). No
test calls the live service (rule 14).
"""

from __future__ import annotations

import html
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.az_legservice import endpoints
from kestrel_ingest.adapters.az_legservice.parse import AZ, TZ, fiscal_links, parse_bill
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import CommitResult, commit_snapshot
from kestrel_ingest.pipeline.host_moves import canonical_url, old_urls, same_document
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import BillSnapshot, FiscalLinkSnap, VersionSnap

from fast.kit import count

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "az_legservice"
SESSION = "57th-2nd-regular"
BILLS = ("HB2001", "HB2003", "HB4161", "HCR2001", "HR2001", "SB1001", "SB1216", "SCM1001")
OPS = ("BillInfo", "StandingByBillNum", "FloorActionsByBill")


def body(op: str, bill: str) -> bytes:
    return (FIX / f"{op}-130-{bill}.xml").read_bytes()


def text(op: str, bill: str) -> str:
    return body(op, bill).decode("utf-8")


def snapshot(bill: str) -> BillSnapshot:
    snap = parse_bill(
        *[body(op, bill) for op in OPS], session=SESSION, session_year=2026, today=date(2026, 12, 4)
    )
    assert snap is not None
    return snap


SB1216_NOTE = FiscalLinkSnap(
    source="az-jlbc",
    source_key="57th-2nd-regular/sb1216.docx",
    title="Fiscal note: Introduced",
    url="https://www.azleg.gov/legtext/57leg/2R/fiscal/SB1216.DOCX.pdf",
    version_key="Introduced Version",
    published_on=date(2026, 2, 5),
)


# --- BillInfo's documents are the service's document list -----------------------------------------


def _attrs(tag: str) -> dict[str, str]:
    return {k: html.unescape(v) for k, v in re.findall(r'(\w+)="([^"]*)"', tag)}


def _doc(a: dict[str, str]) -> tuple[str, str, str, str]:
    path = a["URL"].split("azleg.gov/", 1)[-1]
    return (a["Document_Type"], a["Document_Format"], a["Description"], path.lower())


@pytest.mark.parametrize("bill", BILLS)
def test_billinfo_lists_what_the_documents_log_adds_up_to(bill: str) -> None:
    """DocumentsByBillNum is a log: A adds a document, U replaces it, D deletes it. Played in
    order, it leaves exactly BillInfo's DOCs, so reading BillInfo (already one of the three
    calls) costs no fourth call per bill (decision 0546)."""
    rows = [_attrs(t) for t in re.findall(r"<DOCUMENT ([^>]*)/>", text("DocumentsByBillNum", bill))]
    assert rows and {r["Transaction_Type"] for r in rows} <= {"A", "U", "D"}
    live: set[tuple[str, str, str, str]] = set()
    for r in sorted(rows, key=lambda r: (r["Transaction_Date"], int(r["Item"]))):
        (live.discard if r["Transaction_Type"] == "D" else live.add)(_doc(r))
    info = {_doc(_attrs(t)) for t in re.findall(r"<DOC ([^>]*)/>", text("BillInfo", bill))}
    assert live == info


def test_the_recorded_document_types() -> None:
    types = {
        _attrs(t)["Document_Type"]
        for bill in BILLS
        for t in re.findall(r"<DOC ([^>]*)/>", text("BillInfo", bill))
    }
    assert types == {"A", "B", "F", "P", "S"}


# --- fiscal notes ---------------------------------------------------------------------------------


def test_a_fiscal_note_is_a_link_only_jlbc_note() -> None:
    snap = snapshot("SB1216")
    assert snap.fiscal_links == (SB1216_NOTE,)
    assert fiscal_links(body("BillInfo", "SB1216"), SESSION) == (SB1216_NOTE,)
    # The note is a document, never a version: the text worker does not fetch it.
    assert all("/fiscal/" not in v.url for v in snap.versions)


@pytest.mark.parametrize("bill", [b for b in BILLS if b != "SB1216"])
def test_bills_without_a_fiscal_note_name_none(bill: str) -> None:
    assert snapshot(bill).fiscal_links == ()


def test_versions_are_the_type_b_documents_the_service_names() -> None:
    snap = snapshot("SB1216")
    assert [(v.version_label, v.url) for v in snap.versions] == [
        ("Introduced Version", "https://www.azleg.gov/legtext/57leg/2R/bills/sb1216p.pdf"),
        ("Senate Engrossed Version", "https://www.azleg.gov/legtext/57leg/2R/bills/sb1216s.pdf"),
        ("Chaptered Version", "https://www.azleg.gov/legtext/57leg/2R/laws/0018.pdf"),
    ]


# --- one document under two cases of its path -----------------------------------------------------

API = "https://www.azleg.gov/legtext/57leg/2R/bills/hb2003p.pdf"
OPEN_STATES = "https://www.azleg.gov/legtext/57leg/2r/bills/hb2003p.pdf"


def test_azleg_paths_compare_without_case() -> None:
    assert same_document(OPEN_STATES, API) and same_document(API, OPEN_STATES)
    assert canonical_url(API) == OPEN_STATES
    assert old_urls(API) == [API, OPEN_STATES]
    assert old_urls(OPEN_STATES) == [OPEN_STATES]
    # Only the path's case: the scheme, the host and the rest still count.
    assert not same_document(OPEN_STATES.replace("https", "http"), API)
    assert not same_document(OPEN_STATES, API.replace("hb2003p", "hb2003h"))
    # Any other host keeps exact paths.
    assert not same_document("https://example.gov/A.pdf", "https://example.gov/a.pdf")
    assert canonical_url("https://example.gov/A.pdf") == "https://example.gov/A.pdf"


def _commit(conn: Any, snap: BillSnapshot) -> CommitResult:
    run_id = start_run(conn, snap.source, AZ, "live")
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
        " values (%s, %s, %s, 1, %s, %s) returning id",
        (run_id, snap.source, "https://example.test/x", b"\x00" * 32, f"{snap.source}/{run_id}"),
    )
    raw_id = int(cur.fetchone()[0])
    conn.commit()
    return commit_snapshot(
        conn, snap, run_id=run_id, run_kind="live", raw_object_id=raw_id, timezone=TZ
    )


def _rows(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def test_the_service_takes_over_open_states_versions_without_alerts(conn: Any) -> None:
    """Open States wrote HB 2003 first, with the lower-case URLs it stores. The service's read
    takes over each version at the same file under another case: one row, its text kept, no
    `version.added`, no text job (decision 0546)."""
    from kestrel_ingest.adapters.az_legservice.live import ensure_az

    ensure_az(conn, SESSION)
    az = snapshot("HB2003")
    os_versions = tuple(
        VersionSnap(
            source_version_key=f"{v.version_label}|",
            version_label=v.version_label,
            url=canonical_url(v.url),
            media_type=v.media_type,
        )
        for v in az.versions
    )
    assert all(v.url != w.url for v, w in zip(os_versions, az.versions, strict=True))
    _commit(
        conn,
        az.model_copy(
            update={
                "source": "openstates",
                "source_key": "ocd-bill/az-hb2003",
                "versions": os_versions,
                "actions": az.actions[:1],
                "fiscal_links": (),
            }
        ),
    )
    held = dict(
        _rows(conn, "select lower(url), id from core.bill_versions where removed_at is null")
    )
    assert len(held) == len(az.versions)
    cur = conn.cursor()
    cur.execute("update core.bill_versions set text_sha256 = decode('aa', 'hex')")
    cur.execute("update ingest.jobs set status = 'done' where kind = 'fetch_text'")
    conn.commit()

    done = _commit(conn, az)
    assert [e for e in done.events if e.type == "version.added"] == []
    assert sorted(
        _rows(
            conn,
            "select id, url, text_sha256 is not null from core.bill_versions"
            " where removed_at is null",
        )
    ) == sorted((held[v.url.lower()], v.url, True) for v in az.versions)
    assert (
        count(
            conn,
            "select count(*) from ingest.jobs where kind = 'fetch_text' and status = 'pending'",
        )
        == 0
    )


def test_the_service_writes_the_fiscal_note_without_an_event(conn: Any) -> None:
    from kestrel_ingest.adapters.az_legservice.live import ensure_az

    ensure_az(conn, SESSION)
    done = _commit(conn, snapshot("SB1216"))
    assert not [e for e in done.events if "fiscal" in e.type]
    assert _rows(
        conn,
        "select source, source_key, parse_status, source_url, title, published_on"
        " from core.fiscal_note_packages",
    ) == [
        (
            "az-jlbc",
            "57th-2nd-regular/sb1216.docx",
            "link_only",
            SB1216_NOTE.url,
            "Fiscal note: Introduced",
            date(2026, 2, 5),
        )
    ]


def test_link_fill_gives_held_bills_their_notes_from_stored_answers(
    conn: Any, store: LocalRawStore
) -> None:
    """The bills the adapter wrote before this change get their notes from the BillInfo
    answers already stored, with no request (rule 3), as a silent backfill (rule 5)."""
    from datetime import UTC, datetime

    from kestrel_ingest.adapters.az_legservice.live import ensure_az

    ensure_az(conn, SESSION)
    snap = snapshot("SB1216").model_copy(update={"fiscal_links": ()})
    run_id = start_run(conn, "az-legservice", AZ, "backfill")
    url = endpoints.call_url(endpoints.BILL_INFO, {"SessionID": 130, "BillNum": "SB1216"})
    part = RawPart(
        "BillInfo",
        url,
        datetime(2026, 12, 4, tzinfo=UTC),
        200,
        "text/xml",
        body("BillInfo", "SB1216"),
    )
    ids = store_raw(conn, store, run_id, RawObject(RawRef("az-legservice", "x", {}), (part,)))
    commit_snapshot(
        conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=ids["BillInfo"], timezone=TZ
    )
    assert count(conn, "select count(*) from core.fiscal_note_packages") == 0

    result = link_fill.run_fill(conn, store, "az-legservice", dry_run=True)
    assert count(conn, "select count(*) from core.fiscal_note_packages") == 0
    result = link_fill.run_fill(conn, store, "az-legservice")
    assert not result.errors
    assert _rows(
        conn, "select source, source_key, parse_status from core.fiscal_note_packages"
    ) == [("az-jlbc", "57th-2nd-regular/sb1216.docx", "link_only")]
    assert count(conn, "select count(*) from core.bill_events") == 0
    # A second run writes nothing.
    again = link_fill.run_fill(conn, store, "az-legservice")
    assert not again.errors
    assert count(conn, "select count(*) from core.fiscal_note_packages") == 1
