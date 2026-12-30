"""Bill versions published as HTML pages or Word files (decision 0091), from recorded documents.

South Carolina publishes no PDF, Minnesota and Virginia publish some versions only as HTML, and
Puerto Rico publishes many only as .doc or .docx. Each recorded document parses into its
snapshot (`fixtures/plain_text/snapshots`): the bill text, one paragraph per line, with no
navigation or status sheet. Set KESTREL_UPDATE_SNAPSHOTS=1 to rewrite the snapshots after a
deliberate change, and read the diff. The text job stores such a version's text with no line
table and no page count. California's bill page is not a version's text and is never fetched.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.text import documents
from kestrel_ingest.text.fetch import fetch_text, read_text
from kestrel_ingest.text.hosts import not_version_text
from kestrel_ingest.text.sections import split

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "plain_text"
SNAPSHOTS = FIXTURES / "snapshots"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())
# Every recorded version document, which the snapshot test reads. The CA page is the challenge
# leginfo answers our requests with, so it has no snapshot.
DOCUMENTS = sorted(n for n, m in MANIFEST.items() if m.get("status", 200) == 200)


def _body(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _text(name: str) -> str:
    return read_text(MANIFEST[name]["url"], _body(name), MANIFEST[name]["media_type"]).text


@pytest.mark.parametrize("name", DOCUMENTS)
def test_each_recorded_document_parses_to_its_snapshot(name: str) -> None:
    text = read_text(MANIFEST[name]["url"], _body(name), MANIFEST[name]["media_type"])
    assert text.lines == () and text.page_count is None
    snap = SNAPSHOTS / f"{name}.txt"
    if os.environ.get("KESTREL_UPDATE_SNAPSHOTS") == "1":
        SNAPSHOTS.mkdir(exist_ok=True)
        snap.write_text(text.text + "\n")
    assert text.text + "\n" == snap.read_text()


def test_the_fixtures_match_their_manifest() -> None:
    import hashlib

    for name, m in MANIFEST.items():
        assert hashlib.sha256(_body(name)).hexdigest() == m["sha256"], name


def test_a_south_carolina_bill_page_keeps_the_bill_and_drops_its_status_sheet() -> None:
    text = _text("sc-bill-4754.htm")
    paragraphs = text.split("\n")
    assert paragraphs[0] == "A bill"
    assert paragraphs[1].startswith("TO AMEND THE SOUTH CAROLINA CODE OF LAWS BY ADDING SECTION")
    assert "SECTION 2. This act takes effect upon approval by the Governor." in paragraphs
    # The status sheet, the action history, and the page footer are gone.
    for junk in (
        "STATUS INFORMATION",
        "Sponsors:",
        "HISTORY OF LEGISLATIVE ACTIONS",
        "Download",
        "This web page was last updated",
        "Indicates Matter Stricken",
    ):
        assert junk not in text, junk


def test_a_south_carolina_earlier_version_is_its_text_alone() -> None:
    text = _text("sc-prever-3663_20250115.htm")
    assert text.startswith("A house RESOLUTION\nTO RECOGNIZE AND HONOR THE DUTCH FORK")
    assert "Text matches printed bills" not in text
    assert "South Carolina General Assembly" not in text
    assert "Be it resolved by the House of Representatives:" in text.split("\n")


def test_a_minnesota_version_page_drops_the_site_and_the_line_numbers() -> None:
    text = _text("mn-HF2614-v0.html")
    paragraphs = text.split("\n")
    assert paragraphs[0].startswith("A bill for an act relating to local government;")
    assert "BE IT ENACTED BY THE LEGISLATURE OF THE STATE OF MINNESOTA:" in paragraphs
    # A paragraph that wraps across printed lines reads as one paragraph.
    assert "(1) creation of a homeowners association;" in paragraphs
    for junk in (
        "Skip to main content",
        "House Members",
        "Version List",
        "Jump to page/line",
        "new text begin",
        "1.10",
        "KEY:",
    ):
        assert junk not in text, junk


def test_a_minnesota_bill_keeps_its_first_section() -> None:
    """Minnesota heads its first section "Section 1.", so the public reader shows it."""
    assert [s.heading for s in split(_text("mn-HF2614-v0.html"))] == ["Section 1.", "Sec. 2."]
    # A code section South Carolina quotes is not a heading of the bill.
    assert [s.heading for s in split(_text("sc-bill-4754.htm"))] == ["SECTION 1.", "SECTION 2."]


def test_a_virginia_amendment_page_reads_as_its_instructions() -> None:
    assert _text("va-1115384.HTML").split("\n")[:6] == [
        "2/03/2026",
        "HB 1005",
        "GENERAL LAWS",
        "1. Line 81, introduced, after by",
        "strike",
        "any lawful means, including",
    ]


def test_puerto_rico_word_files_read_in_both_formats() -> None:
    docx = _text("pr-RC0367.docx")
    # Word's automatic clause labels are read from numbering.xml: the resolution amends
    # clause DD and adds clause II, and both labels appear in the text.
    paragraphs = docx.split("\n")
    assert "A. COMISIÓN DE GOBIERNO,…" in paragraphs
    assert any(p.startswith("DD. COMISIÓN DE LA REGIÓN ESTE,") for p in paragraphs)
    assert any(p.startswith("II. COMISIÓN DE LA REGIÓN ESTE CENTRAL,") for p in paragraphs)
    assert docx.split("\n")[4] == "R. de la C. 367"
    assert docx.endswith(
        "Sección 2.-Esta Resolución comenzará a regir inmediatamente después de su aprobación."
    )
    doc = _text("pr-ps0355a-25.doc")
    assert doc.split("\n")[:5] == [
        "GOBIERNO DE PUERTO RICO",
        "20ma. Asamblea 1ra. Sesión",
        "Legislativa Ordinaria",
        "SENADO DE PUERTO RICO",
        "P. del S. 355",
    ]
    assert doc.endswith("Esta Ley comenzará a regir inmediatamente a partir de su aprobación.")


def test_the_bytes_decide_the_format() -> None:
    assert documents.is_docx(_body("pr-RC0367.docx"))
    assert documents.is_doc(_body("pr-ps0355a-25.doc"))
    assert documents.is_html(_body("va-1219075.HTML"))  # a fragment, starting with <br />
    assert not documents.is_html(_body("pr-RC0367.docx"))


def test_a_document_with_nothing_to_read_fails_for_good() -> None:
    url = "https://example.test/x"
    with pytest.raises(PermanentJobError, match="no bill text"):
        read_text(url, b"<html><body><nav>Menu</nav><script>x()</script></body></html>", None)
    # A full page with no bill text element Kestrel knows is not guessed at: its words may be
    # the site's menus.
    with pytest.raises(PermanentJobError, match="no bill text"):
        read_text(
            url,
            b"<html><body><table><tr><td>Home</td><td>Bills</td></tr></table>"
            b"<p>AN ACT relating to taxes.</p></body></html>",
            "text/html",
        )
    # A Word export's later sections are read too.
    assert read_text(
        url,
        b'<html><body><div class="WordSection1"><p>One</p></div><p>Footer</p>'
        b'<div class="WordSection2"><p>Two</p></div></body></html>',
        None,
    ).text == ("One\nTwo")
    with pytest.raises(PermanentJobError, match="no text extractor for image/png"):
        read_text(url, b"\x89PNG\r\n\x1a\n", "image/png")
    # An HTML answer for a listed PDF is an error page, whatever it says.
    with pytest.raises(PermanentJobError, match="an HTML page, not the application/pdf"):
        read_text(url, b"<html>moved</html>", "text/html", "application/pdf")
    with pytest.raises(PermanentJobError, match="unreadable document"):
        read_text(url, documents._CFB_MAGIC + b"\0" * 600, None)


def test_the_california_bill_page_is_not_a_version() -> None:
    assert not_version_text("http://leginfo.legislature.ca.gov/faces/billNavClient.xhtml?bill_id=1")
    assert not not_version_text(
        "https://leginfo.legislature.ca.gov/faces/billPdf.xhtml?bill_id=202520260SCR150"
    )
    # What leginfo answers our requests for it with: a Cloudflare challenge, which holds no text.
    assert MANIFEST["ca-SB633-billNavClient.html"]["status"] == 403
    assert b"Just a moment..." in _body("ca-SB633-billNavClient.html")


def _as_recorded(conn: Any, vid: str, name: str) -> None:
    """Give the test version the recorded document's URL and media type, as the Open States
    load lists them."""
    cur = conn.cursor()
    cur.execute(
        "update core.bill_versions set url = %s, media_type = %s where id = %s",
        (MANIFEST[name]["url"], MANIFEST[name]["media_type"], vid),
    )
    conn.commit()


class _Serving(FixtureFetcher):
    """Serves one recorded document for every URL."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name

    def get(self, url: str) -> Any:
        self.requests.append(url)
        m = MANIFEST[self.name]
        return Response(url, m.get("status", 200), m["media_type"], _body(self.name))


@pytest.mark.parametrize("name", ["pr-RC0367.docx", "pr-ps0355a-25.doc"])
def test_a_sutra_document_is_refused_without_a_request(
    conn: Any, store: LocalRawStore, name: str
) -> None:
    """sutra.oslpr.org's robots.txt disallows /SutraFiles/* and /SutraFilesGen/* for every agent
    (rule 12; K-150). The two Word files above were recorded from there before the text jobs
    knew it; they still test the Word readers, but a job never fetches such a URL again."""
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    _as_recorded(conn, vid, name)
    run_id = start_run(conn, "bill-text", WA, "live")
    serving = _Serving(name)
    with pytest.raises(PermanentJobError, match="robots.txt disallows it"):
        fetch_text(conn, store, serving, run_id, vid)
    assert serving.requests == []


@pytest.mark.parametrize("name", ["sc-bill-4754.htm", "mn-HF2614-v0.html"])
def test_an_html_or_word_version_stores_its_text_and_no_line_table(
    conn: Any, store: LocalRawStore, name: str
) -> None:
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    _as_recorded(conn, vid, name)
    run_id = start_run(conn, "bill-text", WA, "live")
    result = fetch_text(conn, store, _Serving(name), run_id, vid)
    assert result.fetched and result.lines == 0
    [(key, pages)] = _rows(
        conn, "select text_object_key, page_count from core.bill_versions where id = %s", (vid,)
    )
    assert pages is None
    assert store.get(key).decode("utf-8") == (SNAPSHOTS / f"{name}.txt").read_text()[:-1]
    assert _rows(
        conn, "select count(*) from core.bill_version_line_maps where version_id = %s", (vid,)
    ) == [(0,)]
    assert _rows(
        conn, "select count(*) > 0 from core.bill_version_sections where version_id = %s", (vid,)
    ) == [(True,)]
    jobs = [
        json.loads(p) if isinstance(p, str) else p
        for (p,) in _rows(conn, "select payload from ingest.jobs where kind = 'summarize'")
    ]
    assert {"version_id": vid} in jobs
    # Rule 3: the document was stored raw before it was parsed.
    assert _rows(conn, "select count(*) from ingest.raw_objects where source = 'bill-text'") == [
        (1,)
    ]


def test_a_diff_against_an_html_version_names_no_line_in_it(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetch_text(conn, store, FixtureFetcher(), run_id, versions["1128"])
    _as_recorded(conn, versions["1128-S"], "sc-bill-4754.htm")
    fetch_text(conn, store, _Serving("sc-bill-4754.htm"), run_id, versions["1128-S"])
    [(hunks,)] = _rows(
        conn,
        "select hunks from core.bill_version_diffs where from_version_id = %s"
        " and to_version_id = %s",
        (versions["1128"], versions["1128-S"]),
    )
    hunks = json.loads(hunks) if isinstance(hunks, str) else hunks
    assert hunks and all(h["new_at"] is None for h in hunks)
    assert any(h["old_at"] is not None for h in hunks)


def test_the_california_bill_page_fails_for_good_without_a_fetch(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    _as_recorded(conn, vid, "ca-SB633-billNavClient.html")
    fetcher = _Serving("ca-SB633-billNavClient.html")
    with pytest.raises(PermanentJobError, match="a bill page, not the text of a version"):
        fetch_text(conn, store, fetcher, start_run(conn, "bill-text", WA, "live"), vid)
    assert fetcher.requests == []
    assert _rows(conn, "select text_sha256 from core.bill_versions where id = %s", (vid,)) == [
        (None,)
    ]


def test_a_challenge_page_is_an_http_error_and_stores_no_text(
    conn: Any, store: LocalRawStore
) -> None:
    """Any host that answers with a challenge (HTTP 403) fails on its status, before any extractor
    reads the page, so the challenge's words are never stored as text. A retry gets the same page,
    so the job fails for good (decision 0221)."""
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    run_id = start_run(conn, "bill-text", WA, "live")
    with pytest.raises(PermanentJobError, match="HTTP 403, a bot challenge"):
        fetch_text(conn, store, _Serving("ca-SB633-billNavClient.html"), run_id, vid)
    assert _rows(conn, "select text_sha256 from core.bill_versions where id = %s", (vid,)) == [
        (None,)
    ]
