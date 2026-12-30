"""K-248 bulk text readers on their recorded fixtures (decision 0323). No database, no source
call (rule 14)."""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest
from kestrel_ingest.adapters.il_ilga import text as il_text
from kestrel_ingest.adapters.ma_malegislature import text as ma_text
from kestrel_ingest.adapters.tx_tlo import text as tx_text
from kestrel_ingest.text import bulk
from kestrel_ingest.text.pdf_lines import extract

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _target(bill_type: str, number: int, has_text: bool = False) -> bulk.Target:
    return bulk.Target("v", "b", "u", has_text, bill_type, number, "90R", "2027-01-12")


# --- Texas -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://capitol.texas.gov/tlodocs/90R/billtext/pdf/HB01200I.PDF", "90R/HB01200I"),
        ("http://www.capitol.state.tx.us/tlodocs/891/billtext/pdf/SJ00002F.pdf", "891/SJ00002F"),
        ("https://capitol.texas.gov/tlodocs/90R/billtext/html/HB01200I.HTM", None),
        ("https://capitol.texas.gov/tlodocs/90R/analysis/pdf/HB01200I.pdf", None),
    ],
)
def test_texas_key_is_the_session_and_file_a_version_url_names(url: str, key: str | None) -> None:
    assert tx_text.key(url) == key


def test_texas_listing_lines_give_folders_and_file_markers() -> None:
    lines = [
        "05-05-25  07:12PM       <DIR>          house_bills",
        "11-17-26  12:42PM               107114 HB01200I.pdf",
        "",
    ]
    assert tx_text.entries(lines) == [
        tx_text.Entry("house_bills", True, "05-05-25 07:12PM <DIR>"),
        tx_text.Entry("HB01200I.pdf", False, "11-17-26 12:42PM 107114"),
    ]
    with pytest.raises(ValueError):
        tx_text.entries(["drwxr-xr-x 2 ftp ftp 4096 Nov 17 12:42 house_bills"])


def test_texas_recorded_listing_parses_whole() -> None:
    body = gzip.decompress(
        (
            FIXTURES
            / "tx_tlo_text"
            / "LIST_bills_90R_billtext_pdf_house_bills_HB01200_HB01299.txt.gz"
        ).read_bytes()
    )
    found = tx_text.entries(body.decode().splitlines())
    assert found and all(not e.folder for e in found)
    assert "HB01200I.pdf" in {e.name for e in found}


@pytest.mark.parametrize(
    ("bill_type", "number", "group"),
    [("HB", 5, "HB00001_HB00099"), ("HB", 1200, "HB01200_HB01299"), ("SB", 99, "SB00001_SB00099")],
)
def test_texas_group_folder_holds_a_hundred_bills(bill_type: str, number: int, group: str) -> None:
    assert tx_text.group_of(bill_type, number) == group


def test_texas_identity_keeps_only_the_bill_the_file_names() -> None:
    ok, wrong = tx_text.identity([_target("HB", 1200), _target("HB", 1201)], "HB01200I.pdf")
    assert [t.number for t in ok] == [1200] and wrong == 1


# --- shared ----------------------------------------------------------------------------------


def test_a_version_with_text_is_fetched_again_only_when_its_file_changed() -> None:
    empty, full = _target("HB", 1), _target("HB", 1, has_text=True)
    assert bulk.wanted([empty, full], "m1", None) == ([empty], False)
    assert bulk.wanted([full], "m1", "m1") == ([], False)
    assert bulk.wanted([full], "m2", "m1") == ([full], True)


# --- Illinois --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://ilga.gov/documents/legislation/104/HB/PDF/10400HB1016.pdf", "104/10400HB1016"),
        (
            "https://www.ilga.gov/documents/legislation/104/HB/PDF/10400HB1016ham001.pdf",
            "104/10400HB1016ham001",
        ),
        (
            "https://ilga.gov/documents/legislation/104/SB/PDF/10400SB0042enr.pdf",
            "104/10400SB0042enr",
        ),
        # A 'latest version' link names no document; a type or assembly that disagrees is no file.
        ("https://beta.ilga.gov/documents/legislation/104/HB/PDF/10400HB1016lv.pdf", None),
        ("https://ilga.gov/documents/legislation/104/SB/PDF/10400HB1016.pdf", None),
        ("https://ilga.gov/documents/legislation/103/HB/PDF/10400HB1016.pdf", None),
    ],
)
def test_illinois_key_is_the_document_a_version_url_names(url: str, key: str | None) -> None:
    assert il_text.key(url) == key


def test_illinois_listing_gives_each_files_time_and_size() -> None:
    body = gzip.decompress((FIXTURES / "il_ilga" / "text-listing-HB.html.gz").read_bytes())
    rows = il_text.listing(body)
    assert rows["10400HB1016.htm"] == "1/9/2025 4:35 PM 13868"
    assert rows["10400HB1016ham001.htm"] == "3/24/2026 5:05 PM 10387"
    with pytest.raises(ValueError):
        il_text.listing(b"<html>Access Denied</html>")


@pytest.mark.parametrize("name", ["10400HB1016", "10400HB1016ham001"])
def test_illinois_html_gives_the_pdfs_pages_lines_and_words(name: str) -> None:
    folder = FIXTURES / "il_ilga_text"
    html = il_text.read_html((folder / f"{name}.htm").read_bytes())
    pdf = extract((folder / f"{name}.pdf").read_bytes())
    assert [(ln.page, ln.line, ln.text) for ln in html.lines] == [
        (ln.page, ln.line, ln.text) for ln in pdf.lines
    ]
    assert html.page_count == pdf.page_count
    assert html.text.split() == pdf.text.split()
    for ln in html.lines:
        assert html.text[ln.char_start : ln.char_end] == ln.text


def test_illinois_html_keeps_paragraphs() -> None:
    html = il_text.read_html((FIXTURES / "il_ilga_text" / "10400HB1026.htm").read_bytes())
    assert html.page_count == 23
    assert "\nSection 5. The Freedom of Information Act is amended" in html.text
    with pytest.raises(ValueError):
        il_text.read_html(b"<html><body><p>No bill here.</p></body></html>")


# --- Massachusetts ---------------------------------------------------------------------------


def test_massachusetts_key_is_the_court_and_document() -> None:
    assert ma_text.key("https://malegislature.gov/Bills/194/H4585.pdf") == "194/H4585"
    assert ma_text.key("https://malegislature.gov/Bills/194/HD4585.pdf") is None


def test_massachusetts_text_is_title_preamble_and_bill() -> None:
    folder = FIXTURES / "ma_malegislature_bills" / "194"
    body = gzip.decompress((folder / "document-H4248.json.gz").read_bytes())
    text = ma_text.read_document(body).text
    lines = text.split("\n")
    assert lines[0] == "An Act relative to retirement savings"
    assert lines[1].startswith("Whereas, The deferred operation of this act")
    assert all(ln == ln.strip() and "\t" not in ln and "\r" not in ln for ln in lines)
    with pytest.raises(ValueError):
        ma_text.read_document(gzip.decompress((folder / "document-SD1.json.gz").read_bytes()))
