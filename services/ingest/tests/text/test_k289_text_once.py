"""K-289 (decision 0367): bill text is parsed and fetched once.

* A PDF is parsed once, whether or not it prints margin numbers, and reads the same text as
  before (`extract` for a numbered PDF, `extract_plain` for one without numbers).
* A document on the hard-coded disallowed list fails with no robots.txt request, in the job
  worker and in the fleet.
* A listing whose bytes match the last stored listing of its URL is not stored again (rule 4);
  a changed one is stored before it is parsed (rule 3).
* A version whose URL another version's text was fetched from, around when it appeared, takes
  that text, line map and payload without a request, in the job worker and in the fleet; an old
  fetch of the URL is not trusted, and the version is fetched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.jobs import HostJob, Job, PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.text import listings, pdf_lines
from kestrel_ingest.text.fetch import fetch_text, read_text
from kestrel_ingest.text.fleet import Fleet, Item
from kestrel_ingest.text.listings import STATES
from wa_wslws.conftest import connect

from .conftest import FixtureFetcher
from .test_k249_listings import Site
from .test_text_jobs import _load_bill, _rows, _versions

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
NUMBERED = ["wa_text/2025-26/1128/1128-S.pdf", "govinfo_text/117hr9426/BILLS-117hr9426ih.pdf"]
PLAIN = [
    "or_text/HB4022-Enrolled.pdf",
    "govinfo_text/119hjres106/BILLS-119hjres106enr.pdf",
    "ma_text_fixes/194_SD4293.pdf",
]
SUTRA = "https://sutra.oslpr.org/SutraFiles/2025/PC0001.pdf"


# --- one parse per PDF ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", NUMBERED + PLAIN)
def test_a_pdf_is_parsed_once_and_reads_as_before(monkeypatch: Any, name: str) -> None:
    body = (FIXTURES / name).read_bytes()
    before = pdf_lines.extract(body)
    if not before.lines:
        before = pdf_lines.extract_plain(body)
    assert before.text.strip()

    calls: list[int] = []
    parse = pdf_lines._page_texts

    def counted(pdf: bytes) -> tuple[list[str], bool]:
        calls.append(1)
        return parse(pdf)

    monkeypatch.setattr(pdf_lines, "_page_texts", counted)
    got = read_text(f"https://example.test/{name}", body, "application/pdf")
    assert len(calls) == 1
    assert got == before
    assert bool(got.lines) == (name in NUMBERED)


# --- the disallowed list before robots.txt -------------------------------------------------------


class _Robots:
    """A fetcher with the polite client's `allowed`: counts each robots.txt question."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.requests: list[str] = []

    def allowed(self, url: str) -> bool:
        self.asked.append(url)
        return True

    def get(self, url: str) -> Response:
        self.requests.append(url)
        return Response(url, 200, "application/pdf", b"%PDF-")


def test_the_job_worker_asks_no_robots_txt_for_a_disallowed_document(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    vid = _versions(conn)["1128"]
    _rows(conn, "update core.bill_versions set url = %s where id = %s returning id", (SUTRA, vid))
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = _Robots()
    with pytest.raises(PermanentJobError, match="robots.txt disallows it"):
        fetch_text(conn, store, fetcher, run_id, vid)
    assert fetcher.asked == [] and fetcher.requests == []


def test_the_fleet_asks_no_robots_txt_for_a_disallowed_document(store: LocalRawStore) -> None:
    fetcher = _Robots()
    fleet = Fleet(lambda: None, store, fetcher_for=lambda _h, _p: fetcher)

    class _Site:
        pass

    site = _Site()
    site.fetcher = fetcher  # type: ignore[attr-defined]
    job = Job(1, "fetch_text", {"version_id": "v"}, 1, 6)
    item = Item(HostJob(job, "sutra.oslpr.org", True, "b", SUTRA, "application/pdf", False))
    fleet.fetch(site, item)  # type: ignore[arg-type]
    _item, error, permanent = fleet.outcomes.get_nowait()
    assert permanent and error is not None and "robots.txt disallows it" in error
    assert fetcher.asked == [] and fetcher.requests == []


# --- listings stored only when they change -------------------------------------------------------


def _listing_rows(conn: Any) -> int:
    sql = "select count(*) from ingest.raw_objects where source = 'bulk-text'"
    return int(_rows(conn, sql)[0][0])


def test_an_unchanged_listing_is_not_stored_again(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    first = listings.sync(conn, store, STATES["wa"], Site())
    assert first.folders == 3 and first.listings_unchanged == 0
    assert _listing_rows(conn) == 3

    # The same bytes again: listed and read, but no new raw_objects row (rule 4).
    site = Site()
    again = listings.sync(conn, store, STATES["wa"], site)
    assert again.folders == 3 and again.listings_unchanged == 3
    assert len([u for u in site.requests if not u.endswith(".pdf")]) == 3
    assert _listing_rows(conn) == 3

    # A listing that changed is stored before it is read (rule 3), and its file fetched again.
    site = Site(newer={"1128-S2.pdf": "12/31/2099 11:59 PM"})
    changed = listings.sync(conn, store, STATES["wa"], site)
    assert changed.listings_unchanged == 2 and changed.fetched == 1
    assert _listing_rows(conn) == 4


# --- text reused from another version of the same URL --------------------------------------------


def _same_url(conn: Any) -> tuple[str, str, str]:
    """Two versions of HB 1128 given one URL: (donor id, taker id, the URL)."""
    versions = _versions(conn)
    donor, taker = versions["1128-S"], versions["1128-S2"]
    [(url,)] = _rows(conn, "select url from core.bill_versions where id = %s", (donor,))
    _rows(conn, "update core.bill_versions set url = %s where id = %s returning id", (url, taker))
    return donor, taker, url


def _text_rows(conn: Any, vid: str) -> tuple[Any, ...]:
    [row] = _rows(
        conn,
        "select v.text_sha256, v.text_object_key, v.pdf_object_key, v.page_count,"
        " v.text_from_ocr, m.pages, m.lines, m.char_starts, m.char_ends"
        " from core.bill_versions v left join core.bill_version_line_maps m on m.version_id = v.id"
        " where v.id = %s",
        (vid,),
    )
    return row


def _sections(conn: Any, vid: str) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select ordinal, heading, body from core.bill_version_sections where version_id = %s"
        " order by ordinal",
        (vid,),
    )


def test_the_job_worker_reuses_text_fetched_from_the_same_url(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    donor, taker, url = _same_url(conn)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    assert fetch_text(conn, store, fetcher, run_id, donor).fetched
    assert len(fetcher.requests) == 1

    result = fetch_text(conn, store, fetcher, run_id, taker)
    assert result.fetched and result.lines > 0
    assert len(fetcher.requests) == 1  # no second request for the same file
    assert _text_rows(conn, taker) == _text_rows(conn, donor)
    assert [s[1:] for s in _sections(conn, taker)] == [s[1:] for s in _sections(conn, donor)]
    # Its follow-up jobs are queued as a fetched text's are.
    kinds = _rows(
        conn,
        "select kind from ingest.jobs where payload ->> 'version_id' = %s and kind <> 'fetch_text'"
        " order by kind",
        (taker,),
    )
    assert ("summarize",) in kinds


def test_an_old_fetch_of_the_url_is_not_reused(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    donor, taker, url = _same_url(conn)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    fetch_text(conn, store, fetcher, run_id, donor)
    # The donor's file was fetched long before the taker appeared: the URL may serve another
    # file now, so the taker is fetched.
    _rows(
        conn,
        "update ingest.raw_objects set fetched_at = fetched_at - interval '3 days'"
        " where source = 'bill-text' and url = %s returning id",
        (url,),
    )
    assert fetch_text(conn, store, fetcher, run_id, taker).fetched
    assert len(fetcher.requests) == 2


def test_the_fleet_reuses_text_fetched_from_the_same_url(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _load_bill(conn, store)
    donor, taker, url = _same_url(conn)
    run_id = start_run(conn, "bill-text", WA, "live")
    first = FixtureFetcher()
    fetch_text(conn, store, first, run_id, donor)
    _rows(
        conn,
        "update ingest.jobs set status = 'done' where dedupe_key = %s returning id",
        (f"fetch_text:{donor}",),
    )

    fetcher = FixtureFetcher()
    fleet = Fleet(
        lambda: connect(scratch_db),
        store,
        fetcher_for=lambda _host, _pace: fetcher,
        min_interval=0.0,
    )
    counts = fleet.run(until_idle=True)
    assert counts.get("reused") == 1
    assert url not in fetcher.requests and len(fetcher.requests) == len(_versions(conn)) - 2
    assert _text_rows(conn, taker) == _text_rows(conn, donor)
    assert _rows(
        conn, "select status from ingest.jobs where dedupe_key = %s", (f"fetch_text:{taker}",)
    ) == [("done",)]
    statuses = _rows(
        conn, "select distinct status from ingest.jobs where kind = 'fetch_text' order by 1"
    )
    assert statuses == [("done",)], json.dumps(statuses)
