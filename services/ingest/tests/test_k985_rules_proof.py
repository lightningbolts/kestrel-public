"""A page changes the rules only when it proves it is the page asked for (K-985, decision 0878).

The live Washington and federal loaders, with answers a site can give while it is broken: an
empty folder, another folder's listing, another section's file, a short or empty Federal Register
answer, and a backfill that could not read some dates. The files are the recorded ones of K-938
and K-942, changed in memory; no test calls a source (rule 14).
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import test_k938_rules_db as wa
import test_k942_federal_rules as us
from kestrel_ingest.pipeline.runs import load_cursor
from kestrel_ingest.rules import load, us_fr, wa_wac
from test_k938_rules_db import conn as conn  # noqa: F401
from test_k942_federal_rules import conn as us_conn  # noqa: F401

LATER = date(2026, 12, 29)
CURRENT = "select count(*) from core.rule_nodes where code = 'wac' and removed_at is null"


def emptied(name: str) -> bytes:
    """The recorded listing with its heading and no entry, as IIS shows an empty folder."""
    return wa.trim(wa.fixture(name), lambda _p: False)


# --- the WAC -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["wac-root.html", "wac-title-16.html", "wac-chapter-16-104.html"])
def test_an_empty_wac_listing_removes_nothing_and_is_no_complete_walk(
    conn: Any,  # noqa: F811
    tmp_path: Path,
    name: str,
) -> None:
    client = wa.FakeClient(wa.source())
    wa.run_wac(conn, tmp_path, client, "backfill")
    before = wa.snapshot(conn)
    client.files[wa.URL[name]] = emptied(name)
    run = wa.run_wac(conn, tmp_path, client, errors=True, day=LATER)
    assert run.errors
    assert "walk_complete" not in run.counts
    assert wa.snapshot(conn) == before


@pytest.mark.parametrize("name", ["wac-root.html", "wac-title-16.html"])
def test_a_first_load_that_met_an_empty_listing_is_not_complete(
    conn: Any,  # noqa: F811
    tmp_path: Path,
    name: str,
) -> None:
    client = wa.FakeClient(wa.source())
    client.files[wa.URL[name]] = emptied(name)
    run = wa.run_wac(conn, tmp_path, client, "backfill", errors=True)
    assert run.errors and "walk_complete" not in run.counts
    client.files = wa.source()
    # The publish date is the same, and the walk still runs.
    run = wa.run_wac(conn, tmp_path, client)
    assert "walk_skipped" not in run.counts and run.counts["walk_complete"] == 1
    assert wa.rows(conn, CURRENT) == [(34,)]
    assert wa.events(conn) == []


def test_another_folders_listing_is_refused(
    conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = wa.FakeClient(wa.source())
    wa.run_wac(conn, tmp_path, client, "backfill")
    before = wa.snapshot(conn)
    client.files[wa.URL["wac-title-16.html"]] = wa.fixture("wac-chapter-173-219.html")
    run = wa.run_wac(conn, tmp_path, client, errors=True, day=LATER)
    assert [e["message"] for e in run.errors] == ["not the listing of this folder"]
    assert wa.snapshot(conn) == before


def test_another_sections_file_never_overwrites_a_section(
    conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = wa.FakeClient(wa.source())
    wa.run_wac(conn, tmp_path, client, "backfill")
    sql = "select t.* from core.rule_texts t where cite = 'WAC 16-104-150'"
    before = wa.rows(conn, sql)
    client.files[wa.URL["wac-16-104-150.htm"]] = wa.fixture("wac-16-104-140.htm")
    client.files[wa.URL["wac-chapter-16-104.html"]] = wa.fixture("wac-chapter-16-104.html").replace(
        b" 2/20/2023  4:45 PM         1297", b"12/23/2026  7:30 AM         1297"
    )
    run = wa.run_wac(conn, tmp_path, client, errors=True, day=LATER)
    assert any("16-104-140" in e["message"] for e in run.errors)
    assert "walk_complete" not in run.counts
    assert wa.rows(conn, sql) == before


HEADING = (
    b'<!DOCTYPE html ><html><body><div style="text-align:center;margin:0pt;padding:0pt;">'
    b"MEDICAL SAFETY</div></body></html>"
)


def with_group_heading(client: wa.FakeClient, number: str = "149499") -> str:
    """Add a group-heading file to the chapter's folder, as in 'WAC 110-145-183499' (recorded
    2026-12-23: a six-digit number, a heading, and none of a section's field marks)."""
    url = wa.URL["wac-16-104-150.htm"].replace("-150.htm", f"-{number}.htm")
    listing = client.files[wa.URL["wac-chapter-16-104.html"]].decode()
    line = next(p for p in listing.split("<br>") if "-150.htm" in p)
    client.files[wa.URL["wac-chapter-16-104.html"]] = listing.replace(
        line, line + "<br>" + line.replace("-150.htm", f"-{number}.htm"), 1
    ).encode()
    client.files[url] = HEADING
    return url


def test_a_group_heading_does_not_block_its_chapter(
    conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = wa.FakeClient(wa.source())
    url = with_group_heading(client)
    run = wa.run_wac(conn, tmp_path, client, "backfill")
    assert run.counts["group_headings_skipped"] == 1 and run.counts["walk_complete"] == 1
    assert wa.rows(conn, "select 1 from core.rule_nodes where cite like '%149499'") == []
    ((stamp,),) = wa.rows(conn, "select source_stamp from core.rule_nodes where cite = 'WAC 16'")
    assert stamp is not None
    before = wa.snapshot(conn)
    client.requests.clear()
    run = wa.run_wac(conn, tmp_path, client, day=LATER)
    assert [u for u in client.requests if u.endswith(".htm")] == [url]
    assert run.counts["walk_complete"] == 1
    assert wa.snapshot(conn) == before


def test_a_section_file_without_its_text_is_still_an_error(
    conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A file that the chapter's own table names is a section, never a heading."""
    client = wa.FakeClient(wa.source())
    client.files[wa.URL["wac-16-104-150.htm"]] = HEADING
    run = wa.run_wac(conn, tmp_path, client, "backfill", errors=True)
    assert any("no section text" in e["message"] for e in run.errors)
    assert "walk_complete" not in run.counts
    assert wa_wac.is_group_heading(HEADING)
    for page in (
        b"",
        b"<p>Service unavailable</p>",
        HEADING[:-7],
        wa.fixture("wac-16-104-150.htm"),
    ):
        assert not wa_wac.is_group_heading(page)


def test_a_cut_off_or_mixed_section_file_is_refused() -> None:
    page = wa.fixture("wac-16-104-150.htm")
    assert wa_wac.parse_section(page, "WAC 16-104-150").body
    with pytest.raises(wa_wac.WacParseError, match="cut off"):
        wa_wac.parse_section(page[: page.index(b"<!-- field: Text -->")], "WAC 16-104-150")
    mixed = page.replace(b"-->WAC 16-104-150<", b"-->WAC 16-104-140 / WAC 16-104-150<", 1)
    assert mixed != page
    with pytest.raises(wa_wac.WacParseError, match="names"):
        wa_wac.parse_section(mixed, "WAC 16-104-150")


# --- the Washington State Register ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["wsr-2026.html", "wsr-2026-24.html"])
def test_an_empty_register_listing_does_not_finish_the_year(
    conn: Any,  # noqa: F811
    tmp_path: Path,
    name: str,
) -> None:
    client = wa.FakeClient(wa.source())
    client.files[wa.URL[name]] = emptied(name)
    run = wa.run_wsr(conn, tmp_path, client, "backfill", errors=True)
    assert run.errors
    client.files = wa.source()
    wa.run_wsr(conn, tmp_path, client)  # the first scheduled run finds the year's filings
    assert wa.rows(conn, "select count(*) from core.rule_filings") == [(14,)]
    assert wa.events(conn) == []


def test_an_issue_with_only_reprints_does_not_finish_the_year(
    conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = wa.FakeClient(wa.source())
    url = wa.URL["wsr-2026-24.html"]
    client.files[url] = wa.trim(
        client.files[url], lambda p: "/26-24-041.htm" in p or "26-24.htm" in p
    ).replace(b"26-24-041", b"26-23-081")
    run = wa.run_wsr(conn, tmp_path, client, "backfill", errors=True)
    assert any("no filings in 26-24" in e["message"] for e in run.errors)
    client.files = wa.source()
    wa.run_wsr(conn, tmp_path, client)
    assert wa.events(conn) == []


def test_an_issue_not_yet_published_may_be_empty(
    conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    """The source makes a year's empty folders ahead of time (2027's, on 2026-12-23)."""
    client = wa.FakeClient(wa.source())
    client.files[wa.URL["wsr-2026-24.html"]] = emptied("wsr-2026-24.html")
    run = wa.run_wsr(conn, tmp_path, client, "backfill", day=date(2026, 12, 1))
    assert run.errors == []


# --- the Federal Register ------------------------------------------------------------------------

DEC4 = date(2026, 12, 4)
LIVE_DAY = date(2026, 12, 22)
LIVE_WINDOW = us_fr.list_url(date(2026, 12, 16), LIVE_DAY)


def federal_events(conn: Any) -> list[tuple[str, str]]:  # noqa: F811
    return us.events(conn)


def cursor(conn: Any) -> dict[str, Any]:  # noqa: F811
    value = load_cursor(conn, us_fr.ADAPTER, us.US).value
    conn.commit()
    return value


def ready(conn: Any, tmp_path: Path) -> us.FakeClient:  # noqa: F811
    """A Federal Register that production already counts as loaded in full."""
    us.seed_links(conn)
    client = us.FakeClient(us.source())
    client.files[us_fr.list_url(date(2026, 11, 1), date(2026, 11, 1))] = us.empty_page()
    client.files[LIVE_WINDOW] = us.empty_page()
    run = us.run_fr(conn, tmp_path, client, date(2026, 11, 1), "backfill")
    assert run.counts["walk_complete"] == 1
    return client


def test_dates_a_backfill_could_not_read_stay_silent_later(
    us_conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = ready(us_conn, tmp_path)
    window = us_fr.list_url(DEC4, DEC4)
    client.fail[window] = 500
    us.run_fr(us_conn, tmp_path, client, DEC4, "backfill", errors=True)
    assert cursor(us_conn) == {"pending_history": [["2026-12-04", "2026-12-04"]]}
    client.fail.clear()
    us.run_fr(us_conn, tmp_path, client, LIVE_DAY, "live", live_window=True)
    assert us.rows(us_conn, "select document_number from core.rule_filings") == [("2026-24660",)]
    assert federal_events(us_conn) == []
    assert cursor(us_conn) == {}


def test_dates_a_live_run_could_not_read_still_alert(
    us_conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    """A backfill in between leaves them to the live run."""
    client = ready(us_conn, tmp_path)
    window = us_fr.list_url(DEC4, DEC4)
    client.fail[window] = 500
    us.run_fr(us_conn, tmp_path, client, DEC4, "live", errors=True)
    client.fail.clear()
    us.run_fr(us_conn, tmp_path, client, date(2026, 11, 1), "backfill")
    assert cursor(us_conn) == {"pending_windows": [["2026-12-04", "2026-12-04"]]}
    us.run_fr(us_conn, tmp_path, client, LIVE_DAY, "live", live_window=True)
    assert federal_events(us_conn) == [("filing.published", "2026-24660")]
    assert cursor(us_conn) == {}


@pytest.mark.parametrize("fault", ["short", "outside"])
def test_a_short_or_wrong_answer_is_read_again(
    us_conn: Any,  # noqa: F811
    tmp_path: Path,
    fault: str,
) -> None:
    client = ready(us_conn, tmp_path)
    window = us_fr.list_url(DEC4, DEC4)
    page = json.loads(us.fixture("fr-2026-12-04.json"))
    if fault == "short":
        page["count"] = 2
    else:
        page["results"][0]["publication_date"] = "2026-12-03"
    client.files[window] = json.dumps(page).encode()
    run = us.run_fr(us_conn, tmp_path, client, DEC4, "backfill", errors=True)
    assert run.errors and "walk_complete" not in run.counts
    assert us.rows(us_conn, "select count(*) from core.rule_filings") == [(0,)]
    assert cursor(us_conn) == {"pending_history": [["2026-12-04", "2026-12-04"]]}


def test_an_empty_stretch_of_history_is_not_believed() -> None:
    lo, hi = date(2020, 1, 1), date(2020, 6, 30)
    assert "more than a week" in (load._fr_gap([], 0, lo, hi) or "")
    assert load._fr_gap([], 0, date(2020, 1, 4), date(2020, 1, 5)) is None  # a weekend
    assert load._fr_gap([], 0, date(2020, 1, 4), date(2020, 1, 5), True) is None
    assert load._fr_gap([], 0, date(2020, 1, 2), date(2020, 1, 2)) is None
    assert "read again" in (load._fr_gap([], 0, date(2020, 1, 2), date(2020, 1, 2), True) or "")
    assert load._fr_gap([], 3, lo, hi) == "0 of 3 documents received"


def test_a_backfill_leaves_to_the_live_run_what_it_must_alert_on(
    us_conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = ready(us_conn, tmp_path)
    window = us_fr.list_url(DEC4, DEC4)
    client.fail[window] = 500
    us.run_fr(us_conn, tmp_path, client, DEC4, "live", errors=True)
    client.fail.clear()
    run = us.run_fr(us_conn, tmp_path, client, DEC4, "backfill")
    assert run.counts["left_to_live_run"] == 1
    assert us.rows(us_conn, "select count(*) from core.rule_filings") == [(0,)]
    us.run_fr(us_conn, tmp_path, client, LIVE_DAY, "live", live_window=True)
    assert federal_events(us_conn) == [("filing.published", "2026-24660")]


def test_an_empty_answer_does_not_settle_dates_saved_to_read_again(
    us_conn: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    client = ready(us_conn, tmp_path)
    window = us_fr.list_url(DEC4, DEC4)
    client.fail[window] = 500
    us.run_fr(us_conn, tmp_path, client, DEC4, "live", errors=True)
    client.fail.clear()
    good = client.files[window]
    client.files[window] = us.empty_page()
    us.run_fr(us_conn, tmp_path, client, LIVE_DAY, "live", live_window=True, errors=True)
    assert cursor(us_conn) == {"pending_windows": [["2026-12-04", "2026-12-04"]]}
    client.files[window] = good
    us.run_fr(us_conn, tmp_path, client, LIVE_DAY, "live", live_window=True)
    assert federal_events(us_conn) == [("filing.published", "2026-24660")]


def test_a_runs_save_keeps_the_spans_another_run_saved(us_conn: Any) -> None:  # noqa: F811
    live = (DEC4, DEC4, False)
    history = (date(2026, 11, 2), date(2026, 11, 2), True)
    load._write_pending_fr(us_conn, set(), {live})
    load._write_pending_fr(us_conn, set(), {history})
    assert load._read_pending_fr(us_conn)[1] == {live, history}
    load._write_pending_fr(us_conn, {history}, set())
    assert load._read_pending_fr(us_conn)[1] == {live}


@pytest.mark.parametrize(("first", "last", "stored"), [(3, 2, 2), (2, 3, 0)])
def test_the_last_pages_count_is_the_one_that_holds(
    us_conn: Any,  # noqa: F811
    tmp_path: Path,
    first: int,
    last: int,
    stored: int,
) -> None:
    """The Register can correct its count between two pages of one answer."""
    client = ready(us_conn, tmp_path)
    window = us_fr.list_url(LIVE_DAY, LIVE_DAY)
    by_number = {d["document_number"]: d for d in us.fixture_docs(LIVE_DAY)}
    docs = [by_number["2026-26074"], by_number["2026-26085"]]
    pages = [(first, docs[:1], window + "&page=2"), (last, docs[1:], None)]
    for url, (count, results, after) in zip((window, window + "&page=2"), pages, strict=True):
        client.files[url] = json.dumps(
            {"count": count, "results": results, "next_page_url": after}
        ).encode()
    run = us.run_fr(us_conn, tmp_path, client, LIVE_DAY, "backfill", errors=True)
    assert us.rows(us_conn, "select count(*) from core.rule_filings") == [(stored,)]
    assert bool(run.errors) == (stored == 0)
