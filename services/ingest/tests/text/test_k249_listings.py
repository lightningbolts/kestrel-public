"""K-249 (decision 0319): bill text from official directory listings.

* The recorded Washington, Hawaii and Michigan IIS listings and the Connecticut FTP listing
  parse into files with their listed time and size, and a version URL matches its file without
  regard to case or percent-encoding.
* A run on Washington's HB 1128 lists only the folders its versions sit in, fetches each
  version's file once, publishes it through the fleet's writer, and marks the fetch_text jobs
  done. The first run is a backfill and no run writes an event.
* A second run fetches nothing. A file the listing dates after its fetch is fetched again, and
  the same text writes nothing. A job another worker holds is left to it. A listing robots.txt
  disallows skips the state.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.http import Response, RobotsDisallowed
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import listings
from kestrel_ingest.text.listings import STATES, key, parse_dos, parse_iis

from .conftest import TEXT_FIXTURES
from .test_text_jobs import _load_bill, _rows, _versions

LISTINGS = Path(__file__).resolve().parent.parent / "fixtures" / "bulk_text"


def _manifest() -> dict[str, dict[str, Any]]:
    return json.loads((LISTINGS / "manifest.json").read_text())


def _listing(url: str) -> bytes:
    for name, m in _manifest().items():
        if m["url"] == url:
            return gzip.decompress((LISTINGS / name).read_bytes())
    raise KeyError(url)


class Site:
    """Serves the recorded listings and Washington's recorded PDFs by matching key; never calls
    the network."""

    def __init__(self, *, disallow: str | None = None, newer: dict[str, str] | None = None) -> None:
        self.listings = {key(m["url"]).rstrip("/"): n for n, m in _manifest().items()}
        pdfs = json.loads((TEXT_FIXTURES / "manifest.json").read_text())
        self.pdfs = {key(m["url"]): TEXT_FIXTURES / n for n, m in pdfs.items()}
        self.requests: list[str] = []
        self.disallow = disallow
        self.newer = newer or {}  # file name -> listed time to show instead

    def get(self, url: str) -> Response:
        if self.disallow and url.startswith(self.disallow):
            raise RobotsDisallowed(url)
        self.requests.append(url)
        k = key(url).rstrip("/")
        if k in self.listings:
            body = gzip.decompress((LISTINGS / self.listings[k]).read_bytes())
            text = body.decode("latin-1")
            for name, when in self.newer.items():
                text = self._redate(text, name, when)
            return Response(url, 200, "text/html", text.encode("latin-1"))
        if k in self.pdfs:
            return Response(url, 200, "application/pdf", self.pdfs[k].read_bytes())
        return Response(url, 404, "text/html", b"not recorded")

    @staticmethod
    def _redate(text: str, name: str, when: str) -> str:
        """The listing with file `name` dated `when` ('12/31/2099 11:59 PM')."""
        i = text.find(f">{name}</A>")
        if i < 0:
            return text
        start = text.rindex("<br>", 0, i) + 4
        line = text[start:i]
        size_at = line.index("<A HREF")
        size = line[:size_at].split()[-1]
        return f"{text[:start]} {when} {size} {line[size_at:]}{text[i:]}"


# --- parsing ---------------------------------------------------------------------------------


def test_iis_listings_parse_with_local_time_and_size() -> None:
    wa = parse_iis(
        _listing("https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/"),
        "America/Los_Angeles",
    )
    assert len(wa) == 2602
    first = wa[0]
    assert first.path == "/biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf"
    assert (first.modified.year, first.modified.hour, first.modified.minute) == (2025, 17, 41)
    assert first.modified.utcoffset() == timedelta(hours=-8)
    assert first.size == 83287
    assert any(f.path.endswith("/1128-S2.pdf") for f in wa)

    hi = parse_iis(
        _listing("https://data.capitol.hawaii.gov/sessions/session2026/bills/"), "Pacific/Honolulu"
    )
    assert len(hi) == 22646
    assert {f.path.rsplit("/", 1)[1] for f in hi} >= {"HB1_.HTM", "HB1_.pdf"}

    mi = parse_iis(
        _listing("https://legislature.mi.gov/documents/2025-2026/billIntroduced/House/pdf/"),
        "America/Detroit",
    )
    assert len(mi) == 2489
    assert mi[0].path == "/documents/2025-2026/billIntroduced/House/pdf/2025-HIB-4001.pdf"


def test_ftp_listing_parses_dos_lines() -> None:
    lines = _listing("ftp://ftp.cga.ct.gov/2026/tob/h/pdf").decode().splitlines()
    ct = parse_dos(lines, "/2026/tob/h/pdf", "America/New_York")
    assert len(ct) == 1122
    assert ct[0].path == "/2026/tob/h/pdf/2026HB-05001-R00-HB.PDF"
    assert ct[0].size == 479794 and (ct[0].modified.month, ct[0].modified.hour) == (3, 16)
    # Fetched over HTTPS from the same path: the web folders refuse a listing, not the files.
    assert STATES["ct"].fetch_url(ct[0]) == (
        "https://www.cga.ct.gov/2026/tob/h/pdf/2026HB-05001-R00-HB.PDF"
    )


def test_version_urls_match_listed_paths() -> None:
    listed = "/Biennium/2025-26/Pdf/Bills/House%20Bills/1128-S.pdf"
    assert key(
        "http://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House Bills/1128-S.pdf"
    ) == key(listed)
    # Open States spells Connecticut's files on the web host, the adapter on the FTP host.
    assert key("https://www.cga.ct.gov/2026/TOB/H/PDF/2026HB-05001-R00-HB.PDF") == key(
        "ftp://ftp.cga.ct.gov/2026/tob/h/pdf/2026HB-05001-R00-HB.PDF"
    )


# --- a run -----------------------------------------------------------------------------------


def _jobs(conn: Any) -> dict[str, str]:
    return dict(
        _rows(
            conn,
            "select payload ->> 'version_id', status from ingest.jobs where kind = 'fetch_text'",
        )
    )


def _texts(conn: Any) -> dict[str, Any]:
    return dict(
        _rows(
            conn,
            "select v.id::text, v.text_sha256 from core.bill_versions v"
            " join core.bills b on b.id = v.bill_id where b.base_number = 1128",
        )
    )


def test_run_fetches_each_listed_version_once_and_marks_jobs_done(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    events_before = _rows(conn, "select count(*) from core.bill_events")[0][0]
    site = Site()

    counts = listings.sync(conn, store, STATES["wa"], site)

    assert counts.versions == len(versions) == counts.listed == counts.missing_listed
    assert counts.published == len(versions) and counts.failed == 0
    pdfs = [u for u in site.requests if u.endswith(".pdf")]
    assert len(pdfs) == len(set(pdfs)) == len(versions)
    # Only the folders the versions sit in were listed.
    assert len(site.requests) - len(pdfs) == counts.folders == 3
    assert all(t is not None for t in _texts(conn).values())
    assert set(_jobs(conn).values()) == {"done"}
    # Each payload was stored before it was read (rule 3), listings and files alike.
    raw = _rows(conn, "select source, count(*) from ingest.raw_objects group by source")
    assert dict(raw)["bulk-text"] == 3 and dict(raw)["bill-text"] == len(versions)
    runs = _rows(conn, "select kind, status from ingest.runs where adapter = 'bulk-text-wa'")
    assert runs == [("backfill", "succeeded")]
    assert _rows(conn, "select count(*) from core.bill_events")[0][0] == events_before

    # Nothing new: the second run fetches no file and is a live run.
    again = Site()
    counts = listings.sync(conn, store, STATES["wa"], again)
    assert counts.fetched == 0 and not [u for u in again.requests if u.endswith(".pdf")]
    kinds = _rows(conn, "select kind from ingest.runs where adapter = 'bulk-text-wa' order by id")
    assert kinds == [("backfill",), ("live",)]


def test_a_changed_file_is_fetched_again_and_the_same_text_writes_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    listings.sync(conn, store, STATES["wa"], Site())
    before = _texts(conn)
    jobs = _rows(conn, "select count(*) from ingest.jobs")[0][0]

    site = Site(newer={"1128-S2.pdf": "12/31/2099 11:59 PM"})
    counts = listings.sync(conn, store, STATES["wa"], site)
    assert [u.rsplit("/", 1)[1] for u in site.requests if u.endswith(".pdf")] == ["1128-S2.pdf"]
    assert counts.fetched == 1 and counts.unchanged == 1 and counts.published == 0
    assert _texts(conn) == before
    assert _rows(conn, "select count(*) from ingest.jobs")[0][0] == jobs


def test_a_job_another_worker_holds_is_left_to_it(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    held = _versions(conn)["1128-S"]
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set status = 'running', locked_by = 'fleet', locked_at = now()"
        " where dedupe_key = %s",
        (f"fetch_text:{held}",),
    )
    conn.commit()
    counts = listings.sync(conn, store, STATES["wa"], Site())
    assert counts.held == 1
    assert _texts(conn)[held] is None
    assert _jobs(conn)[held] == "running"
    assert counts.published == len(_versions(conn)) - 1


def test_a_listing_robots_disallows_skips_the_state(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    site = Site(disallow="https://lawfilesext.leg.wa.gov/")
    counts = listings.sync(conn, store, STATES["wa"], site)
    assert counts.skipped_robots == 1 and counts.fetched == 0 and site.requests == []
    assert set(_jobs(conn).values()) == {"pending"}


def test_a_report_counts_coverage_and_fetches_no_file(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    site = Site()
    counts = listings.sync(conn, store, STATES["wa"], site, report=True)
    assert counts.listed == counts.versions > 0
    assert not [u for u in site.requests if u.endswith(".pdf")]
    assert set(_jobs(conn).values()) == {"pending"}


def test_a_version_off_the_listing_hosts_is_not_counted(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    other = replace(STATES["wa"], hosts=frozenset({"example.invalid"}))
    counts = listings.sync(conn, store, other, Site())
    assert counts.versions == 0 and counts.folders == 0
