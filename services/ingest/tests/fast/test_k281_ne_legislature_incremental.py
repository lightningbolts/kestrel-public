"""K-281 Nebraska live runs read only what changed (decision 0359).

Every response comes from the pages recorded once from nebraskalegislature.gov
(tests/fixtures/ne_legislature, rule 14), cut to an earlier day as in the K-148 tests. No test
calls the live site.

Checked here: a run whose lists did not change reads no bill page and stores nothing; a bill
whose journal summary rows change is read and writes exactly its new events; the same payloads
again write nothing; a page behind its summary is read again only a few times; the sweep rotates
over every bill; failed bills are retried a few a run, in turn; and a page that differs only in
its CSP nonce counts as unchanged.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

import pytest
from kestrel_ingest.adapters.ne_legislature import live
from kestrel_ingest.adapters.ne_legislature.live import run_live
from kestrel_ingest.adapters.ne_legislature.parse import (
    bill_url,
    covers,
    page_fingerprint,
    parse_bill_page,
    parse_summary,
    summary_url,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from fast.kit import Recorded, assert_changes, assert_idempotent, count, run_events
from fast.test_k148_ne_db import APR8, APR9, LB737_PASSED, Site, at, run, site, trim_list
from fast.test_k148_ne_parse import BILLS, recorded

APR20 = date(2026, 4, 20)
APR21 = date(2026, 4, 21)  # no recorded lists that day or the day before: a quiet day
ORDER = ["LB737", "LB878", "LB1050", "LB1237A", "LR5CA", "LR508"]  # document order


def pages_read(client: Site) -> list[str]:
    by_url = {bill_url(i): n for n, i in BILLS.items()}
    return [by_url[u] for u in client.urls if u in by_url]


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects")


def without_rows(client: Site, url: str, name: str) -> Site:
    """The site with one bill's rows taken out of a calendar list."""
    text = client.routes[url].body.decode()
    rows = list(csv.reader(io.StringIO(text)))
    out = io.StringIO()
    csv.writer(out).writerows([r for r in rows if not r or r[0] != name])
    client.routes[url] = Recorded(out.getvalue().encode(), "text/csv")
    return client


@pytest.fixture
def summary_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """No agenda probes and no sweep: only the summary decides what is read."""
    monkeypatch.setattr(live, "AGENDA_PER_RUN", 0)
    monkeypatch.setattr(live, "SWEEP_PER_RUN", 0)


# --- parsing ------------------------------------------------------------------------------------


def test_summary_rows_are_history_rows() -> None:
    rows = parse_summary(recorded(summary_url(APR9)))
    assert rows["LB737"] == ("Passed on Final Reading 47-1*-1",)
    assert rows["LR508"] == ("Date of introduction", "Laid over")
    page = parse_bill_page(recorded(bill_url(BILLS["LB737"])))
    assert covers(page, APR9, rows["LB737"])
    assert not covers(page, APR8, rows["LB737"])
    # Spaces are collapsed as on the bill page; a row with no Document ID is no bill's.
    later = parse_summary(recorded(summary_url(date(2026, 4, 17))))
    assert later["LB878"][0] == "Presented to Governor on April 10, 2026"
    assert all(name.startswith(("LB", "LR")) for name in later)


def test_a_new_nonce_is_the_same_page() -> None:
    body = recorded(bill_url(BILLS["LR508"]))
    assert b' nonce="6b17406b4b965a7e4c6bdbe58189673b"' in body
    other = body.replace(b"6b17406b4b965a7e4c6bdbe58189673b", b"0123456789abcdef0123456789abcdef")
    assert page_fingerprint(other) == page_fingerprint(body)
    assert page_fingerprint(body.replace(b"Laid over", b"Laid  over")) != page_fingerprint(body)


# --- runs ---------------------------------------------------------------------------------------


def test_unchanged_lists_read_no_bill_page(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, site(APR8), at(APR8, 18))
    run(conn, store, site(APR9), at(APR9, 14))
    rows = raw_rows(conn)
    client = site(APR9)
    quiet = run(conn, store, client, at(APR9, 14, 5))
    # The 4 lists, nothing else: every bill was read in this hour, and no summary row is new.
    assert quiet.counts["requests"] == 4
    assert pages_read(client) == []
    assert quiet.counts["lists_unchanged"] == 1
    assert raw_rows(conn) == rows  # rule 4: nothing stored but the run log
    assert_idempotent(conn, quiet)


def test_a_new_summary_row_reads_its_bill(
    conn: Any, store: LocalRawStore, summary_only: None
) -> None:
    run(conn, store, site(APR8), at(APR8, 18))
    # 2:00 PM: LB 737's passage is neither on its page nor in the summary yet.
    early = without_rows(site(APR9, held={"LB737": APR8}), summary_url(APR9), "LB737")
    run(conn, store, early, at(APR9, 14))
    assert "LB737" not in pages_read(early)
    # 2:05 PM: the summary lists it, and the page shows it. Only LB 737 is read.
    client = site(APR9)
    result = run(conn, store, client, at(APR9, 14, 5))
    assert pages_read(client) == ["LB737"]
    assert result.counts["requests"] == 4 + 1 + 1  # lists, the page, its new recorded vote
    assert_changes(conn, result, LB737_PASSED)
    # 2:10 PM: the same payloads again: nothing read, stored, or written.
    rows = raw_rows(conn)
    client = site(APR9)
    again = run(conn, store, client, at(APR9, 14, 10))
    assert pages_read(client) == []
    assert raw_rows(conn) == rows
    assert_idempotent(conn, again)


def test_a_page_behind_its_summary_is_read_a_few_times(
    conn: Any, store: LocalRawStore, summary_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "LAG_TRIES", 2)
    run(conn, store, site(APR8), at(APR8, 18))
    reads = []
    for minute in (0, 5, 10, 20, 30):
        client = site(APR9, held={"LB737": APR8})  # the page never shows the passage
        result = run(conn, store, client, at(APR9, 14, minute))
        reads.append("LB737" in pages_read(client))
        assert run_events(conn, result.run_id) == [] or minute == 0
    # Read at 2:00, not at 2:05 (within RECHECK), again at 2:10, then left to the sweep.
    assert reads == [True, False, True, False, False]


def test_the_same_pages_swept_write_nothing(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, site(APR20), at(APR20, 6))
    rows = raw_rows(conn)
    client = site(APR21)
    swept = run(conn, store, client, at(APR21, 12))
    assert pages_read(client) == ORDER
    assert swept.counts["same_page"] == 6 and swept.counts["changed"] == 0
    assert raw_rows(conn) == rows + 4  # the day's 4 lists, once; no bill page
    assert_idempotent(conn, swept)
    # Once: the next sweep read takes it from the raw store.
    client = site(APR9)
    later = run(conn, store, client, at(APR9, 17, 30))
    assert "LB737" in pages_read(client) and later.counts["votes_fetched"] == 0


def test_the_sweep_rotates(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "SWEEP_PER_RUN", 2)
    run(conn, store, site(APR20), at(APR20, 6))
    seen = []
    for hour in (12, 13, 14, 15):
        client = site(APR21)
        result = run(conn, store, client, at(APR21, hour))
        seen.append(pages_read(client))
        assert result.counts["requests"] == 4 + 2
    assert seen == [ORDER[0:2], ORDER[2:4], ORDER[4:6], ORDER[0:2]]


def test_failed_bills_are_retried_in_turn(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "RETRY_PER_RUN", 2)
    run(conn, store, site(APR20), at(APR20, 6))
    broken = site(APR21)
    for name in ORDER[1:]:
        broken.routes[bill_url(BILLS[name])] = Recorded(b"busy", "text/html", status=503)
    failed = run_live(conn, broken, store, now=at(APR21, 12), clock=lambda: 0.0)
    assert failed is not None and len(failed.errors) == 5
    monkeypatch.setattr(live, "SWEEP_PER_RUN", 0)
    retried, deferred = [], []
    for minute in (5, 10, 15, 20):
        client = site(APR21)
        result = run(conn, store, client, at(APR21, 12, minute))
        retried.append(pages_read(client))
        deferred.append(result.counts["retry_deferred"])
    assert retried == [ORDER[1:3], ORDER[3:5], ORDER[5:6], []]
    assert deferred == [3, 1, 0, 0]
    # A retried bill reads in full (its fingerprint was dropped) and is unchanged.
    assert run_events(conn, result.run_id) == []


def test_a_trimmed_list_still_parses() -> None:
    # The K-148 helper the tests above lean on keeps a summary's Description column.
    rows = parse_summary(trim_list(recorded(summary_url(APR9))))
    assert set(rows) == {"LB737", "LR508"}


def test_a_new_vote_is_fetched_again_by_the_sweep(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "AGENDA_PER_RUN", 0)
    run(conn, store, site(APR8), at(APR8, 18))
    run(conn, store, site(APR9, held={"LB737": APR8}), at(APR9, 14))
    passed = run(conn, store, site(APR9), at(APR9, 14, 10))
    assert passed.counts["votes_fetched"] == 1  # the Final Reading vote, new to a live run
    # 4:00 PM: the sweep reaches LB 737. Its page is unchanged, but its new vote is read again
    # from the site in case it was corrected; the backfill's votes come from the raw store.
    client = site(APR9)
    swept = run(conn, store, client, at(APR9, 16))
    assert "LB737" in pages_read(client)
    assert swept.counts["votes_fetched"] == 1
    assert swept.counts["unchanged"] >= 1
    assert_idempotent(conn, swept)
    # Once: the next sweep read takes it from the raw store.
    client = site(APR9)
    later = run(conn, store, client, at(APR9, 17, 30))
    assert "LB737" in pages_read(client) and later.counts["votes_fetched"] == 0


def summary_of(name: str, day: date) -> Recorded:
    """A journal summary CSV of `day` made of one bill's history rows of that day, as the
    summary lists them (the site keeps no past summaries but the recorded ones)."""
    page = parse_bill_page(recorded(bill_url(BILLS[name])))
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL)
    writer.writerow(["Document", "Description", "Journal Page", "Document ID"])
    for row in page.history:
        if row.acted_on == day:
            writer.writerow([name, row.description, "1", str(BILLS[name])])
    return Recorded(out.getvalue().encode(), "text/csv")


def test_yesterdays_rows_are_not_news_today(
    conn: Any, store: LocalRawStore, summary_only: None
) -> None:
    apr10, apr13 = date(2026, 4, 10), date(2026, 4, 13)
    run(conn, store, site(APR8), at(APR8, 18))
    # Friday April 10: LB 737 has rows in both summaries (its passage on the 9th, its
    # enrollment on the 10th). It is read once.
    client = site(apr10)
    client.routes[summary_url(apr10)] = summary_of("LB737", apr10)
    friday = run(conn, store, client, at(apr10, 15))
    assert "LB737" in pages_read(client)
    assert friday.counts["lagging"] == 0
    # Monday April 13: today's summary is empty, and Friday's is now the one before. Its rows
    # were seen on Friday, so no bill is read.
    client = site(apr13)
    client.routes[summary_url(apr10)] = summary_of("LB737", apr10)
    monday = run(conn, store, client, at(apr13, 9))
    assert monday.counts["listed_summary_before"] == 1
    assert pages_read(client) == []
    assert monday.counts["requests"] == 4
