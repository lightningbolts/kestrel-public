"""K-131 Iowa fast adapter against a scratch database (decision 0162).

Every response comes from tests/fixtures/ia_legis, recorded once from legis.iowa.gov on
2026-11-26 (`manifest.json` lists what the site answered, 404s included). The site keeps no
earlier state of a page, so the earlier moments of October 2, 2026 the change tests need are
cut from the real pages inside the tests (README.md): Session Daily with fewer lines, HF 2801's
history through its House passage, and its BillBook with only the introduced version. No test
calls the live source (rule 14).
"""

from __future__ import annotations

import gzip
import json
import re
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ia_legis.live import SOURCE, State, run_live
from kestrel_ingest.adapters.ia_legis.parse import (
    IA,
    LOWER,
    UPPER,
    billbook_url,
    history_url,
    journal_url,
    session_daily_url,
)
from kestrel_ingest.adapters.ia_legis.reference import ensure_ia
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run, store_raw
from kestrel_ingest.snapshot import (
    ActionSnap,
    BillSnapshot,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ia_legis"
CENTRAL = ZoneInfo("America/Chicago")
OCT2 = date(2026, 10, 2)
SESSION = "2025-2026"


def at(hour: int, minute: int = 0, day: date = OCT2) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=CENTRAL).astimezone(UTC)


def recorded() -> dict[str, Recorded]:
    """Every URL as the site answered it."""
    out: dict[str, Recorded] = {}
    for url, e in json.loads((FIXTURES / "manifest.json").read_text()).items():
        body = b""
        if "file" in e:
            raw = (FIXTURES / e["file"]).read_bytes()
            body = gzip.decompress(raw) if e["file"].endswith(".gz") else raw
        out[url] = Recorded(
            body, e["media_type"] or "text/html", e["etag"], e["last_modified"], e["status"]
        )
    return out


def prepare(conn: Any) -> None:
    """Iowa and its General Assembly, dated so October 2, 2026 is in session."""
    ensure_ia(conn, SESSION)
    conn.cursor().execute(
        "update core.sessions set start_date = '2025-01-13', end_date = '2026-12-31'"
        " where jurisdiction_id = %s and identifier = %s",
        (IA, SESSION),
    )
    conn.commit()


# --- earlier moments of the day, cut from the real pages -----------------------------------------


def daily_with(body: bytes, keep: set[tuple[str, str]]) -> bytes:
    """The Session Daily fragment with only these (section, bill) lines."""
    text = body.decode()
    chunks = text.split("<h4>")
    out = [chunks[0]]
    for chunk in chunks[1:]:
        section = chunk.split("<", 1)[0].strip()

        def drop(m: re.Match[str], section: str = section) -> str:
            name = re.search(r"billName=([A-Z]+\d+)", m[0])
            return m[0] if name is None or (section, name[1]) in keep else ""

        out.append(re.sub(r"<tr>\s*<td class=\"left\">.*?</tr>", drop, chunk, flags=re.S))
    return "<h4>".join(out).encode()


def history_through(body: bytes, rows: int) -> bytes:
    """A history page with only the first `rows` action rows of the bill's own table."""
    text = body.decode()
    start = text.index('<table class="billActionTable')
    end = text.index("</table>", start)
    table = text[start:end]
    seen = 0

    def cut(m: re.Match[str]) -> str:
        nonlocal seen
        seen += 1
        return m[0] if seen <= rows else ""

    table = re.sub(r"<tr>\s*<td sorttable_customkey.*?</tr>", cut, table, flags=re.S)
    table = re.sub(r"<tr><td></td><td></td><td colspan=\"1\">.*?</tr>", "", table, flags=re.S)
    return (text[:start] + table + text[end:]).encode()


def introduced_only(body: bytes) -> bytes:
    text = body.decode()
    return re.sub(r'<option value="eg?"[^>]*>[^<]*</option>', "", text).encode()


def morning(routes: dict[str, Recorded], keep: set[tuple[str, str]]) -> dict[str, Recorded]:
    """October 2 before the Senate took up HF 2801: Session Daily with only `keep`, HF 2801
    through its House passage, and no journal posted yet."""
    out = dict(routes)
    daily = session_daily_url(OCT2, 91)
    out[daily] = Recorded(daily_with(routes[daily].body, keep), "text/html")
    hist = history_url(91, "HF2801")
    out[hist] = Recorded(history_through(routes[hist].body, 2), "text/html")
    book = billbook_url(91, "HF2801")
    out[book] = Recorded(introduced_only(routes[book].body), "text/html")
    for chamber in (LOWER, UPPER):
        out[journal_url(chamber, OCT2)] = Recorded(b"", "text/html", status=404)
    return out


def afternoon(routes: dict[str, Recorded]) -> dict[str, Recorded]:
    """The real day, but Session Daily names only HF 2801."""
    out = dict(routes)
    daily = session_daily_url(OCT2, 91)
    keep = {
        ("Voted out of Senate", "HF2801"),
        ("Voted out of House", "HF2801"),
        ("Signed by Governor", "HF2801"),
    }
    out[daily] = Recorded(daily_with(routes[daily].body, keep), "text/html")
    return out


HOUSE_LINE = {("Voted out of House", "HF2801")}

# HF 2801 from the House passage to the Governor's signature: 12 new history rows (the 14 less
# the two the morning page had), the move to passed_both and to enacted, the enrolled and signed
# documents, and the two passage roll calls.
HF2801_AFTERNOON = (
    [("HF 2801", "action.added")] * 12
    + [("HF 2801", "stage.changed")] * 2
    + [("HF 2801", "bill.enacted")]
    + [("HF 2801", "version.added")] * 3
    + [("HF 2801", "vote.recorded")] * 2
)


# --- the four required tests --------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    prepare(conn)
    http = ReplayHttp(recorded())
    result = run_live(conn, http, store, now=at(18))
    assert_silent_backfill(conn, result)
    assert result is not None
    assert result.counts["changed"] == 3  # HF 2801, HSB 785, SF 2508
    assert result.counts["roll_calls"] == 4
    assert count(conn, "select count(*) from core.bill_events") == 0
    # Session Daily for today, two pages per bill, and six journals (four are 404s).
    assert result.counts["requests"] == 1 + 3 * 2 + 6
    # Every payload is stored raw before it is parsed (rule 3).
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id) == 9
    )


def test_the_same_payloads_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    prepare(conn)
    http = ReplayHttp(recorded())
    run_live(conn, http, store, now=at(18))

    # Five minutes on: Session Daily is unchanged, so nothing else is read.
    quiet = run_live(conn, http, store, now=at(18, 5))
    assert_idempotent(conn, quiet)
    assert quiet is not None and quiet.counts["requests"] == 1
    assert quiet.counts["bills_with_new_lines"] == 0

    # Forget what was read: every bill and journal is fetched and committed again.
    state = State.load(load_cursor(conn, SOURCE, IA).value)
    state.seen, state.journals, state.journals_at = {}, {}, None
    save_cursor(conn, SOURCE, IA, state.cursor())
    again = run_live(conn, http, store, now=at(18, 10))
    assert_idempotent(conn, again)
    assert again is not None
    assert again.counts["unchanged"] == 3 and again.counts.get("changed", 0) == 0
    assert again.counts["journals_read"] == 2


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    prepare(conn)
    routes = recorded()
    first = run_live(conn, ReplayHttp(morning(routes, HOUSE_LINE)), store, now=at(10))
    assert_silent_backfill(conn, first)

    later = run_live(conn, ReplayHttp(afternoon(routes)), store, now=at(18))
    assert_changes(conn, later, HF2801_AFTERNOON)
    assert later is not None
    # SF 2508's roll calls wait for the bill: the journal is read again on the next pass.
    assert later.counts["roll_calls_no_bill"] == 2
    state = State.load(load_cursor(conn, SOURCE, IA).value)
    assert journal_url(UPPER, OCT2) not in state.journals
    assert journal_url(LOWER, OCT2) in state.journals


def test_a_new_line_alerts_on_the_next_poll(conn: Any, store: LocalRawStore) -> None:
    """The Done-when check: an action Session Daily lists reaches core.bill_events in the first
    run that reads it."""
    prepare(conn)
    routes = recorded()
    run_live(conn, ReplayHttp(morning(routes, set())), store, now=at(8))  # nothing filed yet
    seen = run_live(conn, ReplayHttp(morning(routes, HOUSE_LINE)), store, now=at(9, 5))
    assert seen is not None and seen.status == "succeeded"
    events = run_events(conn, seen.run_id)
    assert ("HF 2801", "bill.introduced") in events
    assert events.count(("HF 2801", "action.added")) == 2
    # The run that first sees the line writes the event: with cron every 5 minutes, the
    # action reaches core.bill_events within 5 minutes of Session Daily listing it. The poll
    # costs Session Daily, HF 2801's two pages, and the journals (due again after 30 minutes).
    assert seen.counts["requests"] == 1 + 2 + 6


def test_vote_sums_for_every_stored_roll_call(conn: Any, store: LocalRawStore) -> None:
    prepare(conn)
    run_live(conn, ReplayHttp(recorded()), store, now=at(18))
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.reported_counts, c.position, count(*) from core.votes v"
        " join core.vote_casts c on c.vote_id = v.id group by 1, 2, 3"
    )
    by_vote: dict[Any, tuple[dict[str, int], Counter[str]]] = {}
    for vote_id, reported, position, n in cur.fetchall():
        entry = by_vote.setdefault(vote_id, (reported, Counter()))
        entry[1][position] += n
    conn.commit()
    assert len(by_vote) == 4
    label = {"aye": "aye", "nay": "nay", "absent": "absent", "not voting": "not_voting"}
    for reported, casts in by_vote.values():
        assert {label[k]: v for k, v in reported.items() if v} == dict(casts)


# --- taking over a bill Open States wrote first ------------------------------------------------


def open_states_hf2801(conn: Any) -> None:
    """HF 2801 as the Open States reader stores it after the House vote: the same two actions,
    the introduced version at the same URLs, and the House roll call's tally."""
    snap = BillSnapshot(
        source="openstates",
        source_key="ocd-bill/ia-hf2801",
        jurisdiction_id=IA,
        session_identifier=SESSION,
        bill_type="HF",
        base_number=2801,
        identifier="HF 2801",
        origin_chamber_id=LOWER,
        title="A bill for an act modifying the major economic growth attraction program.",
        classification=("bill",),
        introduced_on=OCT2,
        actions=(
            ActionSnap(
                acted_on=OCT2,
                chamber_id=LOWER,
                description="Introduced, placed on Ways and Means calendar.",
            ),
            ActionSnap(
                acted_on=OCT2,
                chamber_id=LOWER,
                description="Passed House, yeas 75, nays 17.",
                classification=("passage",),
            ),
        ),
        versions=(
            VersionSnap(
                source_version_key="os-v1",
                version_label="Introduced",
                url="https://www.legis.iowa.gov/docs/publications/LGI/91/attachments/HF2801.html",
                media_type="text/html",
            ),
            VersionSnap(
                source_version_key="os-v2",
                version_label="Introduced",
                url="https://www.legis.iowa.gov/docs/publications/LGI/91/HF2801.pdf",
                media_type="application/pdf",
            ),
        ),
        sponsors=(SponsorSnap(name_raw="COMMITTEE ON WAYS AND MEANS", kind="primary", ordinal=1),),
        votes=(
            VoteSnap(
                source_key="ocd-vote/ia-hf2801-house",
                chamber_id=LOWER,
                voted_on=OCT2,
                motion="Passed House, yeas 75, nays 17.",
                motion_kind="passage",
                threshold="majority_elected",
                result="pass",
                reported_counts={"yes": 75, "no": 17},
            ),
        ),
    )
    run_id = start_run(conn, "openstates", IA, "live")
    raw = RawObject(
        RawRef("openstates", "ia/HF2801", {}),
        (RawPart("legislation", "os://ia", at(12), 200, "application/json", b"os"),),
    )
    ids = store_raw(conn, LocalRawStore(Path("/tmp")), run_id, raw)
    commit_snapshot(
        conn,
        snap,
        run_id=run_id,
        run_kind="live",
        raw_object_id=ids["legislation"],
        timezone="America/Chicago",
    )
    finish_run(conn, run_id, "succeeded", {}, [])


def test_a_bill_open_states_wrote_first_alerts_only_on_what_is_new(
    conn: Any, store: LocalRawStore
) -> None:
    prepare(conn)
    routes = recorded()
    run_live(conn, ReplayHttp(morning(routes, set())), store, now=at(8))
    open_states_hf2801(conn)

    later = run_live(conn, ReplayHttp(afternoon(routes)), store, now=at(18))
    # The same as a bill this adapter held: no second alert for the two actions, the introduced
    # version, or the House roll call Open States announced already.
    expected = list(HF2801_AFTERNOON)
    expected.remove(("HF 2801", "vote.recorded"))
    assert_changes(conn, later, expected)
    assert count(conn, "select count(*) from core.bills") == 1
    assert count(conn, "select count(*) from core.bill_actions where removed_at is null") == 14
    assert count(conn, "select count(*) from core.bill_sponsors where removed_on is null") == 1
    assert (
        count(
            conn,
            "select count(*) from core.votes where removed_at is null and chamber_id = %s",
            LOWER,
        )
        == 1
    )
    cur = conn.cursor()
    cur.execute(
        "select v.url, r.source from core.bill_versions v"
        " join ingest.raw_objects r on r.id = v.raw_object_id where v.removed_at is null order by 1"
    )
    rows = cur.fetchall()
    conn.commit()
    assert {r[1] for r in rows} == {SOURCE}  # the adapter now owns every live version
    assert len(rows) == 5  # LGI and LGE, each as HTML and PDF, and the signed bill


def test_out_of_session_it_runs_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    ensure_ia(conn, SESSION)  # no dates: not in session
    http = ReplayHttp(morning(recorded(), set()))
    assert run_live(conn, http, store, now=at(8)) is not None
    assert run_live(conn, http, store, now=at(8, 2)) is None
