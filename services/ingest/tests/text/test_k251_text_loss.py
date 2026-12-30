"""Text jobs marked dead on real bill texts (K-251), from documents recorded on 2026-11-28.

* Alaska's bill text page prints the bill in a `<pre>` inside `div#draftOverlay`, with each
  printed line number in a `span.unselectable` or bare at the top of a page. The reader knew no
  such element, so every Alaska version read as "the page has no bill text".
* South Carolina's pages that are not Word exports (older bill pages, newer earlier-version
  pages) have no `WordSection` element; their text follows the "(Text matches printed bills
  ...)" note. They read as no bill text too.
* Indiana's `iga.in.gov/pdf-documents/...` answers every path, the site's root and its own
  script included, with the site's empty script shell, marked `X-Cache: Error from cloudfront`.
  That is no PDF, so those jobs stay refused; nothing here works around it.

Each recorded document parses into its snapshot (`fixtures/k251_text/snapshots`). Set
KESTREL_UPDATE_SNAPSHOTS=1 to rewrite them after a deliberate change, and read the diff.
"""

from __future__ import annotations

import hashlib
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
from kestrel_ingest.text import retry_dead
from kestrel_ingest.text.fetch import fetch_text, read_text
from kestrel_ingest.text.sections import split

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "k251_text"
SNAPSHOTS = FIXTURES / "snapshots"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())
TEXTS = sorted(n for n in MANIFEST if not n.startswith("in-"))
SHELLS = sorted(n for n in MANIFEST if n.startswith("in-"))


def _body(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _paragraphs(name: str) -> list[str]:
    m = MANIFEST[name]
    return read_text(m["url"], _body(name), m["media_type"], "text/html").text.split("\n")


def test_the_fixtures_match_their_manifest() -> None:
    for name, m in MANIFEST.items():
        assert hashlib.sha256(_body(name)).hexdigest() == m["sha256"], name


@pytest.mark.parametrize("name", TEXTS)
def test_each_recorded_page_parses_to_its_snapshot(name: str) -> None:
    m = MANIFEST[name]
    text = read_text(m["url"], _body(name), m["media_type"], "text/html")
    assert text.lines == () and text.page_count is None
    snap = SNAPSHOTS / f"{name}.txt"
    if os.environ.get("KESTREL_UPDATE_SNAPSHOTS") == "1":
        SNAPSHOTS.mkdir(exist_ok=True)
        snap.write_text(text.text + "\n")
    assert text.text + "\n" == snap.read_text()
    assert split(text.text)


def test_an_alaska_bill_reads_line_by_line_without_its_line_numbers() -> None:
    paragraphs = _paragraphs("ak-HB0002A.html")
    assert paragraphs[0] == "HOUSE BILL NO. 2"
    # Line 01 of a page carries its number bare ("01&quot;An Act"), the rest in a span.
    assert paragraphs[1].startswith('"An Act establishing the driving while under the influence')
    assert paragraphs[2].startswith("eligible persons charged with driving while")
    assert "BE IT ENACTED BY THE LEGISLATURE OF THE STATE OF ALASKA:" in paragraphs
    # The first line of page 2, whose number is bare.
    assert paragraphs[13].startswith("from consuming alcoholic beverages under AS 12.55.015(a)(13)")
    assert paragraphs[-1] == (
        "* Sec. 19. Except as provided in sec. 18 of this Act, this Act takes effect July 1, 2025."
    )
    text = "\n".join(paragraphs)
    # The site's menus, the breadcrumbs, and the heading above the text are gone.
    for junk in ("Senate", "Bill & Laws", "HB 2 Detail", "FullText", "HB 2:", "Copyright"):
        assert junk not in paragraphs, junk
    assert "The Alaska State Legislature" not in text


def test_an_enrolled_alaska_bill_and_a_resolution_read_too() -> None:
    enrolled = _paragraphs("ak-SB0009Z.html")
    assert enrolled[0] == "Enrolled SB 9"
    assert enrolled[-1] == "* Sec. 7. This Act takes effect July 1, 2026."
    resolution = _paragraphs("ak-HJR0001A.html")
    assert resolution[0] == "HOUSE JOINT RESOLUTION NO. 1"
    assert "BE IT RESOLVED BY THE LEGISLATURE OF THE STATE OF ALASKA:" in resolution


@pytest.mark.parametrize("name", ["sc-1005.htm", "sc-996.htm", "sc-5111.htm"])
def test_a_south_carolina_act_page_reads_after_the_printed_bills_note(name: str) -> None:
    paragraphs = _paragraphs(name)
    assert paragraphs[0].startswith("(A")
    assert paragraphs[1].startswith("AN ACT TO AMEND THE SOUTH CAROLINA CODE OF LAWS")
    assert "Be it enacted by the General Assembly of the State of South Carolina:" in paragraphs
    assert paragraphs[-1] == "__________"
    text = "\n".join(paragraphs)
    for junk in (
        "STATUS INFORMATION",
        "Sponsors:",
        "HISTORY OF LEGISLATIVE ACTIONS",
        "VERSIONS OF THIS BILL",
        "Text matches printed bills",
        "This web page was last updated",
    ):
        assert junk not in text, junk


def test_a_south_carolina_earlier_version_without_word_sections_reads() -> None:
    paragraphs = _paragraphs("sc-prever-70_20260211.htm")
    assert paragraphs[0] == "Committee Report"
    assert "S. 70" in paragraphs
    assert paragraphs[-1] == "----XX----"
    text = "\n".join(paragraphs)
    for junk in ("South Carolina General Assembly", "Indicates Matter Stricken", "last updated"):
        assert junk not in text, junk


@pytest.mark.parametrize("name", SHELLS)
def test_indianas_script_shell_is_still_no_pdf(name: str) -> None:
    m = MANIFEST[name]
    assert b'<div id="root"></div>' in _body(name)
    with pytest.raises(PermanentJobError, match="an HTML page, not the application/pdf"):
        read_text(m["url"], _body(name), m["media_type"], "application/pdf")


def test_a_full_page_without_the_note_still_has_no_bill_text() -> None:
    with pytest.raises(PermanentJobError, match="no bill text"):
        read_text(
            "https://example.test/x",
            b"<html><body><p>Home</p><pre>01 not a bill\n02 either</pre></body></html>",
            "text/html",
        )


class _Serving(FixtureFetcher):
    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name

    def get(self, url: str) -> Any:
        self.requests.append(url)
        return Response(url, 200, "text/html", _body(self.name))


@pytest.mark.parametrize("name", ["ak-HB0002A.html", "sc-1005.htm"])
def test_the_text_job_stores_the_page_text(conn: Any, store: LocalRawStore, name: str) -> None:
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    _rows(
        conn,
        "update core.bill_versions set url = %s, media_type = 'text/html' where id = %s"
        " returning id",
        (MANIFEST[name]["url"], vid),
    )
    run_id = start_run(conn, "bill-text", WA, "live")
    result = fetch_text(conn, store, _Serving(name), run_id, vid)
    assert result.fetched and result.lines == 0
    [(key,)] = _rows(conn, "select text_object_key from core.bill_versions where id = %s", (vid,))
    assert store.get(key).decode("utf-8") == (SNAPSHOTS / f"{name}.txt").read_text()[:-1]


def _dead(conn: Any, host: str, error: str, key: str | None) -> int:
    [(i,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, status, attempts, host, last_error,"
        " finished_at) values ('fetch_text', '{}'::jsonb, %s, 'dead', 1, %s, %s, now())"
        " returning id",
        (key, host, error),
    )
    return int(i)


def test_retry_dead_sets_matching_jobs_back_to_pending(conn: Any) -> None:
    ak, sc = "www.akleg.gov", "www.scstatehouse.gov"
    no_text = "PermanentJobError: https://x: the page has no bill text"
    hit = _dead(conn, ak, no_text, "fetch_text:a")
    older = _dead(conn, ak, no_text, "fetch_text:b")
    newer = _dead(conn, ak, no_text, "fetch_text:b")
    other_reason = _dead(conn, ak, "PermanentJobError: unreadable document", "fetch_text:c")
    other_host = _dead(conn, sc, no_text, "fetch_text:d")
    open_key = _dead(conn, ak, no_text, "fetch_text:e")
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, host) values"
        " ('fetch_text', '{}'::jsonb, 'fetch_text:e', %s) returning id",
        (ak,),
    )

    reason = "the page has no bill text"
    assert retry_dead.run(conn, ak, reason, dry_run=True) == {"matching": 2}
    assert _rows(conn, "select count(*) from ingest.jobs where status = 'dead'") == [(6,)]

    assert retry_dead.run(conn, ak, reason) == {"matching": 2, "retried": 2}
    status = dict(_rows(conn, "select id, status from ingest.jobs"))
    assert (status[hit], status[newer]) == ("pending", "pending")
    for still in (older, other_reason, other_host, open_key):
        assert status[still] == "dead"
    [(attempts, finished)] = _rows(
        conn, "select attempts, finished_at from ingest.jobs where id = %s", (hit,)
    )
    assert (attempts, finished) == (0, None)
    # A second run finds nothing more: the retried jobs are open now.
    assert retry_dead.run(conn, ak, reason) == {"matching": 0, "retried": 0}
    with pytest.raises(ValueError):
        retry_dead.run(conn, ak, " ")
