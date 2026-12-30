"""K-148 Nebraska Legislature runner against a scratch database.

Every response comes from the pages recorded once from nebraskalegislature.gov
(tests/fixtures/ne_legislature, rule 14). The site keeps no history of a page, so a bill as it
stood on an earlier day is its recorded page with the later history rows taken out, and each list
is cut down to the recorded bills. A scan day with no recording answers with the recorded
header-only introduced list of a day off. No test calls the live site.

Checked here: a first run is a silent backfill; an action on an agenda bill reaches
core.bill_events within 15 minutes; the same pages twice write nothing; a recorded vote is read
once; an Open States bill is matched, not doubled; and the final stages of the recorded bills.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ne_legislature.live import ensure_ne, run_live
from kestrel_ingest.adapters.ne_legislature.parse import (
    NE,
    SOURCE,
    agenda_url,
    bill_url,
    introduced_url,
    summary_url,
)
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)
from fast.test_k148_ne_parse import BILLS, MANIFEST, recorded

CENTRAL = timedelta(hours=5)  # CDT, April
NOV27 = date(2026, 11, 27)  # a day off: header-only lists and the empty agenda page
OFF_DAY = {
    "legislation.php": introduced_url(NOV27),
    "summary.php": summary_url(NOV27),
    "agenda.php": agenda_url(NOV27),
}


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC) + CENTRAL


APR8, APR9, APR20 = date(2026, 4, 8), date(2026, 4, 9), date(2026, 4, 20)


# --- the recorded site as of a day ----------------------------------------------------------


def trim_list(body: bytes) -> bytes:
    """A calendar CSV with only the recorded bills' rows. An HTML fallback is kept as is."""
    text = body.decode("utf-8-sig")
    if text.lstrip().startswith("<"):
        return body
    rows = [r for r in csv.reader(io.StringIO(text), skipinitialspace=True) if any(r)]
    at_doc = [h.strip() for h in rows[0]].index("Document")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(rows[0])
    for row in rows[1:]:
        if len(row) > at_doc and re.sub(r"[\s*]", "", row[at_doc]).upper() in BILLS:
            writer.writerow(row)
    return out.getvalue().encode()


_ROW = re.compile(r"<tr>\s*<td[^>]*>\s*([A-Z][a-z]{2} \d{1,2}, \d{4})\s*</td>.*?</tr>", re.S)


def bill_as_of(name: str, day: date) -> bytes:
    """A recorded bill page with its history rows after `day` taken out."""
    page = recorded(bill_url(BILLS[name])).decode("utf-8")

    def keep(m: re.Match[str]) -> str:
        return m[0] if datetime.strptime(m[1], "%b %d, %Y").date() <= day else ""

    return _ROW.sub(keep, page).encode()


INTRODUCED = {
    "LR5CA": date(2025, 1, 10),
    "LB737": date(2026, 1, 7),
    "LB878": date(2026, 1, 8),
    "LB1050": date(2026, 1, 14),
    "LB1237A": date(2026, 3, 6),
    "LR508": date(2026, 4, 9),
}


class Site(ReplayHttp):
    """The recorded site; an unrecorded calendar list answers as a day off."""

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Response:
        page = url.split("/calendar/")[-1].split("?")[0]
        if url not in self.routes and page in OFF_DAY:
            self.urls.append(url)
            return Response(url, 200, "text/csv", recorded(OFF_DAY[page]), None, None)
        return super().get(url, etag=etag, last_modified=last_modified)

    def fetched(self, name: str) -> bool:
        return bill_url(BILLS[name]) in self.urls


def site(day: date, *, held: dict[str, date] | None = None) -> Site:
    """The site on `day`. `held` keeps a bill's page as it stood on an earlier day."""
    routes: dict[str, Recorded] = {}
    for url in MANIFEST:
        if "/calendar/" in url:
            routes[url] = Recorded(trim_list(recorded(url)), "text/csv")
        elif "view_votes" in url:
            routes[url] = Recorded(recorded(url), "text/html")
    for name, introduced in INTRODUCED.items():
        if introduced <= day:
            as_of = (held or {}).get(name, day)
            routes[bill_url(BILLS[name])] = Recorded(bill_as_of(name, as_of), "text/html")
    return Site(routes)


def run(conn: Any, store: LocalRawStore, client: Site, now: datetime) -> RunResult:
    result = run_live(conn, client, store, now=now, clock=lambda: 0.0)
    assert result is not None
    assert result.errors == [], result.errors
    return result


def stage(conn: Any, bill_type: str, number: int) -> tuple[str, str | None]:
    cur = conn.cursor()
    cur.execute(
        "select stage, executive_action from core.bills where jurisdiction_id = %s"
        " and bill_type = %s and base_number = %s",
        (NE, bill_type, number),
    )
    row = cur.fetchone()
    conn.commit()
    return str(row[0]), row[1]


LR508_INTRODUCED = [
    ("LR 508", "action.added"),  # Date of introduction
    ("LR 508", "action.added"),  # Laid over
    ("LR 508", "bill.introduced"),
    ("LR 508", "sponsor.changed"),
    ("LR 508", "version.added"),
]
LB737_PASSED = [  # Passed on Final Reading 47-1*-1, and its roll call
    ("LB 737", "action.added"),
    ("LB 737", "stage.changed"),
    ("LB 737", "vote.recorded"),
]


# --- tests ----------------------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    client = site(APR8)
    result = run(conn, store, client, at(APR8, 18))
    assert_silent_backfill(conn, result)
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NE) == 5
    assert not client.fetched("LR508")  # not yet introduced
    # Every payload is stored raw before it is parsed (rule 3).
    assert count(
        conn, "select count(*) from ingest.raw_objects where source = %s and url = %s",
        SOURCE, bill_url(BILLS["LB737"]),
    ) == 1  # fmt: skip


def test_agenda_action_within_15_minutes(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, site(APR8), at(APR8, 18))
    # 2:00 PM: nothing new posted yet for LB 737; the new LR 508 is introduced.
    first = run(conn, store, site(APR9, held={"LB737": APR8}), at(APR9, 14))
    assert_changes(conn, first, LR508_INTRODUCED)
    # LB 737 passes on Final Reading. 2:05 PM: read 5 minutes ago, not read again.
    client = site(APR9)
    early = run(conn, store, client, at(APR9, 14, 5))
    assert not client.fetched("LB737")
    assert run_events(conn, early.run_id) == []
    # 2:10 PM: the agenda bill is read again, and the passage is an event.
    client = site(APR9)
    late = run(conn, store, client, at(APR9, 14, 10))
    assert client.fetched("LB737")
    assert_changes(conn, late, LB737_PASSED)
    assert stage(conn, "LB", 737) == ("passed_both", None)
    # Its earlier recorded votes come from the raw store; only the new one is fetched.
    assert late.counts["votes_fetched"] == 1 and late.counts["votes_cached"] >= 2
    # 2:25 PM: the same pages again write nothing.
    assert_idempotent(conn, run(conn, store, site(APR9), at(APR9, 14, 25)))


def test_day_after_writes_the_expected_events(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, site(APR8), at(APR8, 18))
    result = run(conn, store, site(APR9), at(APR9, 14))
    assert_changes(conn, result, LR508_INTRODUCED + LB737_PASSED)
    assert_idempotent(conn, run(conn, store, site(APR9), at(APR9, 14, 30)))


def test_matches_the_openstates_bill(conn: Any, store: LocalRawStore) -> None:
    ensure_ne(conn, 109)
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, id, 'ne-legislature', 'LB', 737, 'LB 737', 'A bill', 'in_committee',"
        " '\\x00', now() from core.sessions where jurisdiction_id = %s and identifier = '109'",
        (NE, NE),
    )
    conn.commit()
    assert_silent_backfill(conn, run(conn, store, site(APR20), at(APR20, 12)))
    assert count(
        conn, "select count(*) from core.bills where jurisdiction_id = %s and bill_type = 'LB'"
        " and base_number = 737", NE,
    ) == 1  # fmt: skip
    assert stage(conn, "LB", 737) == ("enacted", "signed")


def test_final_stages(conn: Any, store: LocalRawStore) -> None:
    assert_silent_backfill(conn, run(conn, store, site(APR20), at(APR20, 12)))
    assert stage(conn, "LB", 737) == ("enacted", "signed")
    assert stage(conn, "LBA", 1237) == ("enacted", "without_signature")
    assert stage(conn, "LB", 878)[0] == "vetoed"
    assert stage(conn, "LB", 1050)[0] == "dead"
    assert stage(conn, "LR", 508)[0] == "passed_both"  # one house: adopted is final
    assert stage(conn, "LRCA", 5)[0] == "dead"
    # Votes sum to their reported counts (AGENTS.md section 6).
    assert count(
        conn, "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s", NE,
    ) == 23  # fmt: skip


def test_out_of_session_runs_once_a_day(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, site(APR8), at(APR8, 18))
    cur = conn.cursor()
    cur.execute(
        "update core.sessions set end_date = '2026-04-17' where jurisdiction_id = %s", (NE,)
    )
    conn.commit()
    day = NOV27
    assert run(conn, store, site(APR20), at(day, 9)) is not None
    assert run_live(conn, site(APR20), store, now=at(day, 9, 2), clock=lambda: 0.0) is None
