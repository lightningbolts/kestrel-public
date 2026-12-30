"""Congress bill text from govinfo (decision 0046), from recorded PDFs only.

H.J.Res. 106 (119th) has four text versions in BILLSTATUS: introduced, engrossed, received in
the Senate, and enrolled. The first three print margin line numbers; the enrolled print has
none. The BILLSTATUS backfill stores the four versions and queues no text job (rule 5). The
text backfill queues them behind live work, and the text worker writes text, sections, and
diffs for all four, with a line table for the three numbered prints and none for the enrolled
one (decisions 0077 and 0100). A version whose text job died before that fix is queued again
by `text.backfill --retry-dead`.

H.Res. 1650 (119th), an engrossed House resolution, also prints no margin numbers; its recorded
PDF was one of the dead versions in production.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.congress.billstatus import parse_bill, pdf_url
from kestrel_ingest.congress.store import importer
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import backfill
from kestrel_ingest.text.backfill import PRIORITY, due_versions, queue
from kestrel_ingest.text.fetch import read_text
from kestrel_ingest.text.pdf_lines import extract
from kestrel_ingest.text.sections import split
from kestrel_ingest.text.worker import run
from wa_wslws.conftest import HOST

from .conftest import FakeModel, FixtureFetcher

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GOVINFO = FIXTURES / "govinfo_text"
BILLSTATUS = FIXTURES / "k04" / "billstatus" / "BILLSTATUS-119hjres106.xml"
TODAY = date(2026, 11, 22)
PACKAGES = [f"BILLS-119hjres106{c}" for c in ("ih", "eh", "rds", "enr")]


def _rows(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def test_billstatus_versions_point_at_the_printed_pdf() -> None:
    snap = parse_bill(BILLSTATUS.read_bytes(), TODAY)
    assert [v.source_version_key for v in snap.versions] == PACKAGES
    assert [v.version_label for v in snap.versions] == [
        "Introduced in House",
        "Engrossed in House",
        "Received in Senate",
        "Enrolled Bill",
    ]
    # Dates are Eastern calendar dates (rule 7); the enrolled version has none and sorts last.
    assert [v.version_date for v in snap.versions] == [
        date(2025, 7, 14),
        date(2025, 9, 3),
        date(2025, 9, 4),
        None,
    ]
    assert snap.versions[0].url == (
        "https://www.govinfo.gov/content/pkg/BILLS-119hjres106ih/pdf/BILLS-119hjres106ih.pdf"
    )
    assert {v.media_type for v in snap.versions} == {"application/pdf"}
    # The public law package (PLAW-119publ50) is not a bill version.
    assert all(v.source_version_key.startswith("BILLS-") for v in snap.versions)


def test_a_congress_pdf_reads_its_margin_lines_and_paragraphs() -> None:
    text = extract((GOVINFO / "117hr9426" / "BILLS-117hr9426ih.pdf").read_bytes())
    assert len(text.lines) == 14
    assert [(ln.page, ln.line) for ln in text.lines[-4:]] == [(2, 1), (2, 2), (2, 3), (2, 4)]
    paragraphs = text.text.split("\n")
    # A word broken at the line end joins with no space; the heading is its own paragraph.
    assert paragraphs[0] == (
        "Be it enacted by the Senate and House of Representa-tives of the United States of"
        " America in Congress assembled,"
    )
    assert paragraphs[1] == "SECTION 1. PROHIBITION."
    # Page 2 sits further right on the page, but it continues the paragraph from page 1.
    assert len(paragraphs) == 3
    # The capitalized heading starts the one section, the base of an amendment draft. The
    # enacting clause belongs to no section, and the title is on the unnumbered cover.
    sections = split(text.text)
    assert [(s.ordinal, s.heading, s.change_kind) for s in sections] == [(1, "SECTION 1.", "none")]
    assert sections[0].body == "\n".join(paragraphs[1:])
    # A heading quoted inside inserted text is not a section of the bill.
    quoted = (
        "Be it enacted,\nSECTION 1. AMENDMENT.\nInsert the following:\n\u201cSEC. 9. NEW.\u201d"
    )
    assert [s.heading for s in split(quoted)] == ["SECTION 1."]
    assert paragraphs[2].endswith("or in elaborate or outrageous gendered cos-tumes.")


def test_an_engrossed_house_resolution_reads_as_plain_text() -> None:
    """The production case of decision 0100: no margin numbers, so no line table, and the text
    without the page number atop page 2 or the print footer."""
    name = "BILLS-119hres1650eh"
    text = read_text(pdf_url(name), (GOVINFO / "119hres1650" / f"{name}.pdf").read_bytes(), None)
    assert text.lines == ()
    assert text.page_count == 2
    paragraphs = text.text.split("\n")
    assert paragraphs[:3] == [
        "H. Res. 1650",
        "In the House of Representatives, U. S.,",
        "November 10, 2026.",
    ]
    # The paragraph runs on across the page break, and the word broken there joins.
    resolved = paragraphs[3]
    assert resolved.startswith("Resolved, That upon adoption of this resolution")
    assert "Committee on Fi-nancial Services or their respective designees;" in resolved
    assert resolved.endswith("and (2) one motion to recommit.")
    assert paragraphs[-1] == "Clerk."
    assert "HRES 1650 EH" not in text.text
    # One "Text" section, the public page's body (decision 0056).
    assert [(s.ordinal, s.heading) for s in split(text.text)] == [(1, "Text")]


def _assert_text_without_lines(conn: Any, version_id: str) -> None:
    """The version has text, sections, and a diff with a numbered neighbour, and no line table;
    the diff's hunks name a page and line in the neighbour and none in this version."""
    assert _rows(
        conn,
        "select text_sha256 is not null, text_object_key is not null, page_count > 0"
        " from core.bill_versions where id = %s",
        (version_id,),
    ) == [(True, True, True)]
    assert _rows(
        conn, "select count(*) from core.bill_version_lines where version_id = %s", (version_id,)
    ) == [(0,)]
    assert _rows(
        conn,
        "select count(*) > 0 from core.bill_version_sections where version_id = %s",
        (version_id,),
    ) == [(True,)]
    diffs = _rows(
        conn,
        "select from_version_id::text = %s, hunks from core.bill_version_diffs"
        " where %s in (from_version_id::text, to_version_id::text)",
        (version_id, version_id),
    )
    assert diffs
    for is_from, hunks in diffs:
        hunks = json.loads(hunks) if isinstance(hunks, str) else hunks
        mine, theirs = ("old_at", "new_at") if is_from else ("new_at", "old_at")
        assert hunks and all(h[mine] is None for h in hunks)
        assert any(h[theirs] is not None for h in hunks)


def _load(conn: Any, tmp: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(BILLSTATUS.name, BILLSTATUS.read_bytes())
    backfill = Run(conn, "govinfo-billstatus", "backfill", commit_every=None)
    url = "https://www.govinfo.gov/bulkdata/BILLSTATUS/119/hjres/test.zip"
    raw = record_raw(conn, DirStore(tmp), backfill.id, "govinfo-billstatus", url, buf.getvalue())
    importer(today=TODAY)(conn, backfill, [raw])
    backfill.finish()
    conn.commit()
    assert backfill.errors == []


def test_text_backfill_fetches_congress_versions(
    conn: Any, store: LocalRawStore, tmp_path: Path
) -> None:
    _load(conn, tmp_path / "billstatus")
    versions = dict(
        _rows(
            conn,
            "select v.source_version_key, v.id::text from core.bill_versions v"
            " join core.bills b on b.id = v.bill_id where b.identifier = 'H.J.Res. 106'",
        )
    )
    assert sorted(versions) == sorted(PACKAGES)
    # Rule 5: the backfill wrote versions and no event. It queued each version's text job,
    # behind live work (decision 0312), so the manual backfill finds nothing to queue.
    assert _rows(
        conn,
        "select count(*) from ingest.jobs where kind = 'fetch_text' and priority between 6 and 8",
    ) == [(4,)]
    assert _rows(conn, "select count(*) from ingest.jobs where kind <> 'fetch_text'") == [(0,)]
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]
    assert due_versions(conn, "ocd-jurisdiction/country:us/government", None) == []
    # As if those jobs had run and stored nothing (a load before decision 0312): the manual
    # backfill queues them again.
    _rows(conn, "update ingest.jobs set status = 'done' where kind = 'fetch_text' returning id")

    due = due_versions(conn, "ocd-jurisdiction/country:us/government", None)
    assert sorted(due) == sorted(versions.values())
    assert due_versions(conn, "ocd-jurisdiction/country:us/state:wa/government", None) == []
    assert queue(conn, due) == 4
    assert queue(conn, due) == 0  # one open job per version
    assert _rows(
        conn,
        "select distinct priority from ingest.jobs"
        " where kind = 'fetch_text' and status = 'pending'",
    ) == [(PRIORITY,)]

    fetcher = FixtureFetcher(GOVINFO / "119hjres106")
    counts = run(conn, store, fetcher, FakeModel())
    # Every print gets text, a summary, and a detailed summary. The enrolled print has no margin
    # numbers, so it is read as plain text with no line table (decision 0077). The backfill
    # fetches wait behind the related-bills job each fetch queues (K-54), so the bill's related
    # list is refreshed after each of the four.
    # One policy direction for the bill (K-856).
    assert counts == {"done": 17}
    assert sorted(fetcher.requests) == sorted(pdf_url(p) for p in PACKAGES)
    lines = dict(
        _rows(
            conn,
            "select v.source_version_key, count(l.*) from core.bill_versions v"
            " left join core.bill_version_lines l on l.version_id = v.id"
            " where v.id = any(%s::uuid[]) group by 1",
            (list(versions.values()),),
        )
    )
    assert lines == {p: (0 if p.endswith("enr") else 13) for p in PACKAGES}
    enrolled = versions[next(p for p in PACKAGES if p.endswith("enr"))]
    assert _rows(
        conn, "select count(*) from core.bill_version_line_maps where version_id = %s", (enrolled,)
    ) == [(0,)]
    # Neighbours only (decision 0050): introduced to engrossed, engrossed to received, received
    # to enrolled. The last diff's hunks name no line in the enrolled print.
    assert _rows(conn, "select count(*) from core.bill_version_diffs") == [(3,)]
    _assert_text_without_lines(conn, enrolled)
    assert _rows(conn, "select count(*) from ingest.jobs where status = 'dead'") == [(0,)]

    # Nothing is due again, dead or not.
    us = "ocd-jurisdiction/country:us/government"
    assert due_versions(conn, us, None) == []
    assert due_versions(conn, us, None, retry_dead=True) == []
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]

    # An unsectioned resolution gets one "Text" section, so the public page can print it
    # (decision 0056).
    texted = list(versions.values())
    heads = _rows(
        conn,
        "select distinct heading from core.bill_version_sections"
        " where version_id = any(%s::uuid[])",
        (texted,),
    )
    assert heads == [("Text",)]

    # Text stored before that split: `--sections` queues it, and the job splits the stored text
    # again with no new fetch.
    conn.cursor().execute(
        "delete from core.bill_version_sections where version_id = %s", (texted[0],)
    )
    conn.commit()
    due = due_versions(conn, us, None, sections=True)
    assert due == [texted[0]]
    assert queue(conn, due) == 1
    again = FixtureFetcher(GOVINFO / "119hjres106")
    run(conn, store, again, FakeModel())
    assert again.requests == []
    assert _rows(
        conn, "select heading from core.bill_version_sections where version_id = %s", (texted[0],)
    ) == [("Text",)]
    assert due_versions(conn, us, None, sections=True) == []
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]


def test_retry_dead_queues_a_print_that_died_for_no_line_numbers(
    conn: Any,
    store: LocalRawStore,
    tmp_path: Path,
    scratch_db: str,
    monkeypatch: Any,
    capsys: Any,
) -> None:
    """Before decision 0077 the enrolled print's job died with "no margin line numbers". The
    plain text backfill leaves a dead version alone; `--retry-dead` queues it again, and the job
    now stores its text, sections, and diff with no line table (decision 0100)."""
    _load(conn, tmp_path / "billstatus")
    versions = dict(
        _rows(
            conn,
            "select v.source_version_key, v.id::text from core.bill_versions v"
            " join core.bills b on b.id = v.bill_id where b.identifier = 'H.J.Res. 106'",
        )
    )
    enrolled = versions["BILLS-119hjres106enr"]
    us = "ocd-jurisdiction/country:us/government"
    # The backfill queued the four text jobs itself (decision 0312).
    assert _rows(
        conn, "select count(*) from ingest.jobs where kind = 'fetch_text' and status = 'pending'"
    ) == [(4,)]
    # The enrolled job died as it did in production; the others are still pending.
    conn.cursor().execute(
        "update ingest.jobs set status = 'dead', attempts = 1, finished_at = now(),"
        " last_error = %s where kind = 'fetch_text' and payload ->> 'version_id' = %s",
        (f"{pdf_url('BILLS-119hjres106enr')}: the PDF has no margin line numbers", enrolled),
    )
    conn.commit()
    run(conn, store, FixtureFetcher(GOVINFO / "119hjres106"), FakeModel())
    assert _rows(conn, "select text_sha256 from core.bill_versions where id = %s", (enrolled,)) == [
        (None,)
    ]
    assert due_versions(conn, us, None) == []
    assert due_versions(conn, us, None, retry_dead=True) == [enrolled]

    # The command the worker job `text-retry-dead` runs.
    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL",
        f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{scratch_db}",
    )
    assert backfill.main(["--jurisdiction", "us", "--retry-dead", "--dry-run"]) == 0
    assert capsys.readouterr().out == "1 versions need text; dry run, nothing queued\n"
    assert backfill.main(["--jurisdiction", "us", "--retry-dead"]) == 0
    assert capsys.readouterr().out == "1 versions need text; queued 1 fetch_text jobs\n"

    fetcher = FixtureFetcher(GOVINFO / "119hjres106")
    run(conn, store, fetcher, FakeModel())
    assert fetcher.requests == [pdf_url("BILLS-119hjres106enr")]
    _assert_text_without_lines(conn, enrolled)
    assert due_versions(conn, us, None, retry_dead=True) == []
    # The old dead job stays as history; the new one is done.
    assert _rows(
        conn,
        "select status from ingest.jobs where kind = 'fetch_text'"
        " and payload ->> 'version_id' = %s order by id",
        (enrolled,),
    ) == [("dead",), ("done",)]
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]
