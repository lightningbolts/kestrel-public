"""K-490 Iowa journals that cannot be read are read again, a bounded number of times
(decision 0542).

From 2026-12-03 the legislature's site answered some journal requests with a 200 bot-check page
of HTML in place of the file or its 404; pypdf read it as "PdfStreamError: Stream has ended
unexpectedly". `challenge-20261204.html.gz` is one of those pages exactly as production stored
it (raw object 1706660, SJNL of 2026-12-03). A journal cut short is the recorded House journal
of October 2 cut in half. No test calls the live source (rule 14).
"""

from __future__ import annotations

import gzip
import http.client
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.ia_legis.live import JOURNAL_ATTEMPTS, SOURCE, State, run_live
from kestrel_ingest.adapters.ia_legis.parse import IA, JOURNAL_SOURCE, LOWER, journal_url
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor

from fast.kit import Recorded, ReplayHttp, count, run_events
from fast.test_k131_ia_legis_db import (
    HOUSE_LINE,
    OCT2,
    afternoon,
    at,
    morning,
    prepare,
    recorded,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ia_legis"
HJNL = journal_url(LOWER, OCT2)
HJNL_REF = "91/HJNL/2026-10-02"
GOOD = (FIXTURES / "hjnl-20261002.pdf").read_bytes()
CUT = GOOD[: len(GOOD) // 2]
CHALLENGE = gzip.decompress((FIXTURES / "challenge-20261204.html.gz").read_bytes())
HF2801_VOTE = ("HF 2801", "vote.recorded")


@dataclass
class FlakyHttp(ReplayHttp):
    """ReplayHttp that raises for the URLs in `fail`, as http.client does when a body ends
    before its Content-Length."""

    fail: set[str] = field(default_factory=set)

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Response:
        if url in self.fail:
            self.urls.append(url)
            raise http.client.IncompleteRead(CUT, len(GOOD) - len(CUT))
        return super().get(url, etag=etag, last_modified=last_modified)


def with_house_journal(body: bytes, media_type: str = "application/pdf") -> dict[str, Recorded]:
    routes = afternoon(recorded())
    routes[HJNL] = Recorded(body, media_type)
    return routes


def started(conn: Any, store: LocalRawStore) -> None:
    """A morning backfill with no journal posted, so the runs after it are live."""
    prepare(conn)
    run_live(conn, ReplayHttp(morning(recorded(), HOUSE_LINE)), store, now=at(10))


def state(conn: Any) -> State:
    return State.load(load_cursor(conn, SOURCE, IA).value)


def stored_house_journals(conn: Any) -> int:
    return count(
        conn,
        "select count(*) from ingest.raw_objects where source = %s and url = %s",
        JOURNAL_SOURCE,
        HJNL,
    )


def house_errors(result: RunResult | None) -> list[str]:
    assert result is not None
    return [e["error"] for e in result.errors if e["ref"] == HJNL_REF]


def test_a_journal_cut_short_is_stored_and_read_again_next_pass(
    conn: Any, store: LocalRawStore
) -> None:
    started(conn, store)
    cut = run_live(conn, ReplayHttp(with_house_journal(CUT)), store, now=at(18))
    assert cut is not None and cut.status == "partial"
    (error,) = house_errors(cut)
    assert error.startswith("PDF cut short: no %%EOF")
    assert f"attempt 1 of {JOURNAL_ATTEMPTS}" in error
    assert stored_house_journals(conn) == 1  # stored raw before it is read (rule 3)
    # HF 2801's Senate roll call only: the House one is in the journal that was cut short.
    assert run_events(conn, cut.run_id).count(HF2801_VOTE) == 1
    held = state(conn)
    assert HJNL not in held.journals  # its SHA is not recorded as done
    assert held.journal_retry[HJNL]["attempts"] == 1
    assert held.journal_retry[HJNL]["error"].startswith("PDF cut short")

    # The good copy on the next pass is read and its roll call written once, as a live run.
    good = run_live(conn, ReplayHttp(with_house_journal(GOOD)), store, now=at(18, 30))
    assert good is not None and good.status == "succeeded", good and good.errors
    assert run_events(conn, good.run_id) == [HF2801_VOTE]
    held = state(conn)
    assert HJNL in held.journals and HJNL not in held.journal_retry

    # Unchanged on the pass after: skipped, nothing new stored or written.
    same = run_live(conn, ReplayHttp(with_house_journal(GOOD)), store, now=at(19))
    assert same is not None and same.status == "succeeded"
    assert same.counts["journals_unchanged"] == 1
    assert run_events(conn, same.run_id) == []
    assert stored_house_journals(conn) == 2


def test_a_bot_check_page_in_place_of_the_journal_is_read_again(
    conn: Any, store: LocalRawStore
) -> None:
    """The production case: a 200 HTML page where the journal (or its 404) should be."""
    started(conn, store)
    routes = with_house_journal(CHALLENGE, "text/html")
    page = run_live(conn, ReplayHttp(routes), store, now=at(18))
    (error,) = house_errors(page)
    assert error.startswith(f"not a PDF: text/html, {len(CHALLENGE)} bytes")
    assert stored_house_journals(conn) == 1
    assert HJNL not in state(conn).journals

    # The next pass answers the real 404: the journal is not posted, and nothing is pending.
    routes[HJNL] = Recorded(b"", "text/html", status=404)
    gone = run_live(conn, ReplayHttp(routes), store, now=at(18, 30))
    assert house_errors(gone) == []
    assert HJNL not in state(conn).journal_retry


def test_a_short_read_is_a_fetch_error_and_is_read_again(conn: Any, store: LocalRawStore) -> None:
    started(conn, store)
    short = run_live(conn, FlakyHttp(with_house_journal(GOOD), fail={HJNL}), store, now=at(18))
    (error,) = house_errors(short)
    assert error.startswith("IncompleteRead")
    assert stored_house_journals(conn) == 0  # nothing whole arrived to store or parse
    entry = state(conn).journal_retry[HJNL]
    assert entry["attempts"] == 1 and entry["sha"] is None
    assert entry["error"].startswith("IncompleteRead")

    good = run_live(conn, ReplayHttp(with_house_journal(GOOD)), store, now=at(18, 30))
    assert good is not None and run_events(conn, good.run_id) == [HF2801_VOTE]


def test_it_gives_up_reporting_after_the_limit_but_still_reads_a_good_copy(
    conn: Any, store: LocalRawStore
) -> None:
    started(conn, store)
    when = [at(12 + n // 2, 30 * (n % 2)) for n in range(JOURNAL_ATTEMPTS + 2)]
    results = [
        run_live(conn, ReplayHttp(with_house_journal(CUT)), store, now=now) for now in when[:-1]
    ]
    for n, result in enumerate(results[: JOURNAL_ATTEMPTS - 1], start=1):
        (error,) = house_errors(result)
        assert f"attempt {n} of {JOURNAL_ATTEMPTS}" in error
    (last,) = house_errors(results[JOURNAL_ATTEMPTS - 1])
    assert last.startswith("PDF cut short")
    assert f"gave up after {JOURNAL_ATTEMPTS} passes" in last
    quiet = results[JOURNAL_ATTEMPTS]
    assert quiet is not None and quiet.status == "succeeded", quiet and quiet.errors
    assert house_errors(quiet) == []
    assert quiet.counts["journals_given_up"] == 1
    # The same broken bytes are stored once, not on every pass.
    assert stored_house_journals(conn) == 1

    good = run_live(conn, ReplayHttp(with_house_journal(GOOD)), store, now=when[-1])
    assert good is not None and good.status == "succeeded"
    assert run_events(conn, good.run_id) == [HF2801_VOTE]
    assert HJNL not in state(conn).journal_retry
