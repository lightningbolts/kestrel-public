"""K-05b: the Washington live runner, from recorded fixtures only (AGENTS.md rule 14).

The change feeds under fixtures/wa_wslws/live/ were recorded once from the live service
(record.py, `record_live`). The feeds list every bill of the day; the client below keeps only
the bills whose payloads were recorded for K-05, so a run never asks for an unrecorded bill
unless a test wants it to fail.
"""

from __future__ import annotations

import gzip
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.adapter import WashingtonAdapter, bill_number
from kestrel_ingest.adapters.wa_wslws.live import (
    LiveAdapter,
    State,
    current_biennium,
    discover,
    is_due,
    main,
    meeting_digests,
    run_live,
    status_digests,
    waiting_vote,
)
from kestrel_ingest.adapters.wa_wslws.parse import parse_bill
from kestrel_ingest.adapters.wa_wslws.replay import BIENNIUM, FixtureClient, ReplayAdapter
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import Cursor, RawObject
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from .conftest import FIXTURES

LIVE = FIXTURES / "live"
DAY = date(2026, 2, 11)
NEXT = date(2026, 2, 12)
PACIFIC = ZoneInfo("America/Los_Angeles")
NS = {"w": endpoints.NS}
# Sample bills with lines in the 2026-02-11 and 2026-02-12 feeds.
BILLS = {1710, 2215, 6024, 6132}
CRONTAB = Path(__file__).resolve().parents[4] / "infra" / "cron" / "crontab"


def at(day: date, hour: int = 20) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=PACIFIC).astimezone(UTC)


def keep(xml: bytes, numbers: set[int]) -> bytes:
    """The recorded feed with only these bills' entries."""
    root = ET.fromstring(xml)
    for el in list(root):
        if bill_number(el.findtext("w:BillId", "", NS) or "") not in numbers:
            root.remove(el)
    return ET.tostring(root, xml_declaration=True, encoding="utf-8")


def read(name: str) -> bytes:
    data = (LIVE / name).read_bytes()
    return gzip.decompress(data) if name.endswith(".gz") else data


FEEDS = {
    endpoints.status_changes_by_date(BIENNIUM, DAY, DAY): "status-changes-2026-02-11.xml",
    endpoints.status_changes_by_date(
        BIENNIUM, DAY, NEXT
    ): "status-changes-2026-02-11-to-2026-02-12.xml",
    endpoints.introduced_since(DAY): "introduced-since-2026-02-11.xml",
    endpoints.legislation_by_year(2025): "legislation-2025.xml.gz",
    endpoints.legislation_by_year(2026): "legislation-2026.xml.gz",
}


class LiveClient(FixtureClient):
    """Recorded feeds (filtered to `numbers`) and recorded bill payloads. Requests for the bills
    in `fail` answer HTTP 503, as an outage would."""

    def __init__(self, numbers: set[int] = BILLS, fail: set[int] | None = None) -> None:
        super().__init__(FIXTURES)
        self.numbers = numbers
        self.fail = fail or set()
        self.urls: list[str] = []

    def get(self, url: str) -> Response:
        self.urls.append(url)
        if any(re.search(rf"billNumber={n}\b", url) for n in self.fail):
            return Response(url, 503, "text/html", b"")
        if url in FEEDS:
            return Response(url, 200, "text/xml", keep(read(FEEDS[url]), self.numbers))
        if "GetCommitteeMeetings?" in url:  # the recorded three weeks, whatever the start day
            return Response(url, 200, "text/xml", read("meetings-2026-02-11-to-2026-03-04.xml"))
        return super().get(url)


class DayAdapter(LiveAdapter, ReplayAdapter):
    """The live adapter, with the payloads dated after the client's as-of day dropped
    (the K-05 replay rule), so a day's run sees that day's bill."""

    def __init__(self, client: Any, biennium: str, today: date) -> None:
        WashingtonAdapter.__init__(self, client, biennium, today=lambda: today)
        self.parsed = {}
        self.fixtures = getattr(client, "client", client)  # under the run's request counter


def run(conn: Any, store: LocalRawStore, client: LiveClient, now: datetime) -> Any:
    client.as_of = local(now)
    return run_live(conn, client, store, now=now, clock=lambda: 0.0, make_adapter=DayAdapter)


def local(now: datetime) -> date:
    return now.astimezone(PACIFIC).date()


def in_session(conn: Any) -> None:
    ensure_wa(conn, "2025-2026")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', false,"
        " '2026-01-12', '2026-03-12')",
        (WA,),
    )
    conn.commit()


def patch_cursor(conn: Any, **values: Any) -> None:
    value = load_cursor(conn, "wa-wslws", WA).value
    save_cursor(conn, "wa-wslws", WA, Cursor({**value, **values}))


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    n = int(cur.fetchone()[0])
    conn.commit()
    return n


def events(conn: Any, run_id: int) -> list[tuple[str, str, str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number, k.type, k.dedupe_key, e.occurred_on::text"
        " from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " join core.bills b on b.id = e.bill_id where e.run_id = %s order by 1, 2, 3",
        (run_id,),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows  # type: ignore[return-value]


def fetched(client: LiveClient) -> set[int]:
    return {
        int(m[1]) for u in client.urls if (m := re.search(r"GetLegislation\?.*billNumber=(\d+)", u))
    }


def backfilled(conn: Any, store: LocalRawStore) -> None:
    """The first run (a backfill as of 2026-02-11), and the daily refresh marked done so the
    tests below need no roster or report payloads."""
    in_session(conn)
    first = run(conn, store, LiveClient(), at(DAY, 9))
    assert first is not None and first.status == "succeeded", first and first.errors
    patch_cursor(conn, daily_on=DAY.isoformat())


# --- change discovery (no database) -------------------------------------------------------------


def test_change_discovery_against_the_cursor() -> None:
    """The cursor holds the lines committed from the 02-11 feed; the next poll's feed (02-11 to
    02-12) gives exactly the bills with a line not committed yet."""
    before = status_digests(read("status-changes-2026-02-11.xml"))
    state = State(
        biennium=BIENNIUM,
        through=DAY.isoformat(),
        seen={f"{BIENNIUM}/{n}": d for n, d in before.items()},
        agendas={
            a: {"m": d, "bills": None}
            for a, d in meeting_digests(read("meetings-2026-02-11-to-2026-03-04.xml")).items()
        },
    )
    stored: list[RawObject] = []
    client = LiveClient(numbers=set(range(1000, 10000)))
    found = discover(client, state, NEXT, stored.append)

    def lines(name: str) -> dict[int, Counter[tuple[str, str]]]:
        out: dict[int, Counter[tuple[str, str]]] = {}
        for el in ET.fromstring(read(name)).findall("w:LegislativeStatus", NS):
            n = bill_number(el.findtext("w:BillId", "", NS) or "")
            if n is not None:
                key = (
                    el.findtext("w:HistoryLine", "", NS) or "",
                    el.findtext("w:ActionDate", "", NS) or "",
                )
                out.setdefault(n, Counter())[key] += 1
        return out

    old, new = (
        lines("status-changes-2026-02-11.xml"),
        lines("status-changes-2026-02-11-to-2026-02-12.xml"),
    )
    grew = {n for n, c in new.items() if c - old.get(n, Counter())}
    introduced = {
        bill_number(el.findtext("w:BillId", "", NS) or "")
        for el in ET.fromstring(read("introduced-since-2026-02-11.xml")).findall(
            "w:Legislation", NS
        )
    }
    assert grew and grew <= found.numbers
    assert found.numbers == grew | (introduced - {None})
    assert 6024 in found.numbers  # its first 2026-02-12 line
    # The feeds were stored before they were read (rule 3), and agendas were not read.
    assert [p.name for p in stored[0].parts] == ["status_changes", "introduced", "meetings"]
    assert len(client.urls) == 3


def test_a_changed_meeting_refetches_its_agenda() -> None:
    meetings = meeting_digests(read("meetings-2026-02-11-to-2026-03-04.xml"))
    agendas: dict[str, dict[str, Any]] = {a: {"m": d, "bills": None} for a, d in meetings.items()}
    agendas["33955"] = {"m": "an older digest", "bills": [2215]}
    state = State(biennium=BIENNIUM, through=DAY.isoformat(), seen={}, agendas=agendas)
    client = LiveClient(numbers=set())
    found = discover(client, state, DAY, lambda raw: None)
    assert len(client.urls) == 4  # three feeds and the one changed agenda
    assert {1710, 1759, 2215} <= found.numbers  # new agenda, plus the bill that left it
    assert found.agendas["33955"]["m"] == meetings["33955"]
    assert found.counts["agendas_changed"] == 1


def test_a_floor_vote_waits_for_its_roll_call() -> None:
    folder = FIXTURES / BIENNIUM / "1710"
    snap = parse_bill({f.stem: f.read_bytes() for f in folder.glob("*.xml")}, BIENNIUM)
    assert waiting_vote(snap, NEXT) is None
    no_votes = snap.model_copy(update={"votes": ()})
    assert waiting_vote(no_votes, NEXT) == NEXT
    assert waiting_vote(no_votes, NEXT + timedelta(days=4)) is None  # too old to wait for
    # A roll call whose casts miss the counts holds its alerts, so the runner keeps fetching it
    # for a correction.
    short = tuple(v.model_copy(update={"casts": v.casts[1:]}) for v in snap.votes)
    assert waiting_vote(snap.model_copy(update={"votes": short}), NEXT) == NEXT


def test_current_biennium() -> None:
    assert current_biennium(date(2026, 2, 11)) == "2025-26"
    assert current_biennium(date(2025, 6, 1)) == "2025-26"
    assert current_biennium(date(2026, 12, 2)) == "2027-28"  # prefiling for 2027
    assert current_biennium(date(2027, 1, 11)) == "2027-28"


def test_out_of_session_runs_at_its_idle_pace() -> None:
    now = at(date(2026, 6, 1))
    recent = State(biennium=BIENNIUM, checked_at=(now - timedelta(minutes=2)).isoformat())
    old = State(biennium=BIENNIUM, checked_at=(now - timedelta(hours=25)).isoformat())
    cursor = {"biennium": BIENNIUM}
    assert not is_due(recent, cursor, False, now)
    assert is_due(old, cursor, False, now)
    assert is_due(recent, cursor, True, now)  # in session, every start runs
    assert is_due(State(), {}, False, now)  # no cursor: the backfill runs at once
    unfinished = State(biennium=BIENNIUM, checked_at=recent.checked_at, backfill={"done": 1})
    assert is_due(unfinished, cursor, False, now)


def test_refuses_to_start_without_the_bot_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_BOT_DOMAIN", raising=False)
    monkeypatch.delenv("SCRAPER_CONTACT_EMAIL", raising=False)
    with pytest.raises(RuntimeError, match="rule 13"):
        main([])


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_cron_runs_the_live_runner_as_a_poller() -> None:
    # K-762 (decision 0726): a one-hour poller started each minute, no longer every two minutes.
    lines = [
        line
        for line in CRONTAB.read_text().splitlines()
        if "kestrel_ingest.adapters.wa_wslws.live" in line and not line.startswith("#")
    ]
    assert len(lines) == 1
    assert lines[0].startswith("* * * * * flock -n ")
    assert "--hours 1" in lines[0] and "slot.sh" not in lines[0]
    assert (
        "/srv/kestrel/infra/worker/run.sh python -m kestrel_ingest.adapters.wa_wslws.live"
        in (lines[0])
    )


def test_live_feed_fixtures_are_small() -> None:
    for path in LIVE.iterdir():
        assert path.stat().st_size < 1_000_000, path


# --- runs against a scratch database --------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    client = LiveClient()
    result = run(conn, store, client, at(DAY, 9))
    assert result is not None and result.status == "succeeded"
    assert fetched(client) == BILLS
    assert count(conn, "select count(*) from ingest.runs where kind = 'backfill'") == 1
    assert count(conn, "select count(*) from core.bills") == len(BILLS)
    assert count(conn, "select count(*) from core.bill_events") == 0
    # Text jobs only, at the backlog tiers behind live work (decision 0312).
    assert count(conn, "select count(*) from ingest.jobs where kind <> 'fetch_text'") == 0
    assert count(conn, "select count(*) from ingest.jobs where priority not between 6 and 8") == 0
    # The listings were stored raw, and the cursor starts the live window at the backfill day.
    assert count(conn, "select count(*) from ingest.raw_objects where url like %s", "%ByYear%") == 2
    cursor = load_cursor(conn, "wa-wslws", WA).value
    assert cursor["through"] == DAY.isoformat() and "backfill" not in cursor


def test_a_stopped_backfill_resumes(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    save_cursor(
        conn,
        "wa-wslws",
        WA,
        Cursor(
            {
                "biennium": BIENNIUM,
                "through": DAY.isoformat(),
                "backfill": {"numbers": [1710, 2215], "done": 1},
            }
        ),
    )
    client = LiveClient()
    result = run(conn, store, client, at(DAY, 9))
    assert result is not None and result.status == "succeeded"
    assert fetched(client) == {2215}
    assert count(conn, "select count(*) from ingest.runs where kind = 'backfill'") == 1


def test_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    # The first live run reads every bill in the day's feed: no source changed, so nothing.
    second = run(conn, store, LiveClient(), at(DAY, 20))
    assert second is not None and second.status == "succeeded", second.errors
    assert second.counts["changed"] == 0 and second.counts["unchanged"] > 0
    assert events(conn, second.run_id) == []
    # The next poll of the same feed finds every line committed: no bill is fetched.
    client = LiveClient()
    third = run(conn, store, client, at(DAY, 20) + timedelta(minutes=2))
    assert third is not None and third.status == "succeeded"
    assert fetched(client) == set() and third.counts["bills"] == 0
    assert events(conn, third.run_id) == []
    # K-290: the three feeds answer the bytes the last poll stored, so nothing is stored (3
    # raw objects before; decision 0368).
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", third.run_id) == 0
    )


def test_a_status_change_writes_exactly_its_events(conn: Any, store: LocalRawStore) -> None:
    """HB 1710's third reading on 2026-02-12 (the K-05 change pair), found by the live poll."""
    backfilled(conn, store)
    run(conn, store, LiveClient(), at(DAY, 20))  # commits the 02-11 lines
    patch_cursor(conn, daily_on=NEXT.isoformat())
    client = LiveClient()
    result = run(conn, store, client, at(NEXT, 20))
    assert result is not None and result.status == "succeeded", result.errors
    assert 6132 not in fetched(client)  # no new line
    assert {1710, 6024} <= fetched(client)
    got = [
        (t, k if t != "action.added" else "*", d)
        for b, t, k, d in events(conn, result.run_id)
        if b == "HB 1710"
    ]
    assert Counter(got) == Counter(
        {
            ("action.added", "*", "2026-02-12"): 4,
            ("stage.changed", "passed_committee>passed_origin", "2026-02-12"): 1,
            (
                "version.added",
                "http://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House Bills/"
                "1710-S3.E.pdf",
                "2026-02-12",
            ): 1,
            ("vote.recorded", "wa-wslws:2025-26:House:31:2026-02-12", "2026-02-12"): 1,
        }
    )
    assert (
        count(
            conn, "select count(*) from ingest.runs where id = %s and kind = 'live'", result.run_id
        )
        == 1
    )
    # Every event came through the committer, which queued its match_event job (K-08).
    orphans = count(
        conn,
        "select count(*) from core.bill_events e where e.run_id = %s and not exists (select 1"
        " from ingest.jobs j where j.kind = 'match_event'"
        " and (j.payload->>'event_id')::bigint = e.event_id)",
        result.run_id,
    )
    assert orphans == 0


def test_the_cursor_does_not_pass_a_failed_bill(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    failing = LiveClient(fail={2215})
    result = run(conn, store, failing, at(DAY, 20))
    assert result is not None and result.status == "partial"
    assert [e["ref"] for e in result.errors] == [f"{BIENNIUM}/2215"]
    cursor = load_cursor(conn, "wa-wslws", WA).value
    assert cursor["retry"] == {f"{BIENNIUM}/2215": {"attempts": 1}}
    assert cursor["seen"][f"{BIENNIUM}/2215"] == []  # its lines are still new
    assert cursor["seen"][f"{BIENNIUM}/1710"]
    # The next poll fetches only the failed bill, and it commits.
    client = LiveClient()
    again = run(conn, store, client, at(DAY, 20) + timedelta(minutes=2))
    assert again is not None and again.status == "succeeded", again.errors
    assert fetched(client) == {2215}
    cursor = load_cursor(conn, "wa-wslws", WA).value
    assert cursor["retry"] == {} and cursor["seen"][f"{BIENNIUM}/2215"]


def test_out_of_session_the_run_keeps_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")  # no dated session: out of session
    now = at(DAY, 9)
    assert run(conn, store, LiveClient(), now) is not None  # the backfill runs at once
    patch_cursor(conn, daily_on=DAY.isoformat())
    runs = count(conn, "select count(*) from ingest.runs")
    assert run(conn, store, LiveClient(), now + timedelta(minutes=2)) is None
    assert count(conn, "select count(*) from ingest.runs") == runs  # nothing written
    later = run(conn, store, LiveClient(), now + timedelta(minutes=4))
    assert later is None  # still within the idle pace of the last check
    patch_cursor(conn, daily_on=NEXT.isoformat())
    nxt = run(conn, store, LiveClient(), at(NEXT, 9) + timedelta(minutes=5))
    assert nxt is not None and nxt.status == "succeeded"


def test_daily_refresh_loads_the_roster_and_reports(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    run(conn, store, LiveClient(numbers={1710}), at(DAY, 9))  # backfill
    unlinked = (
        "select count(*) from core.bill_sponsors s join core.bills b on b.id = s.bill_id"
        " where b.base_number = 1710 and s.person_id is null"
    )
    before = count(conn, unlinked)
    assert before > 0, "with no roster yet, the backfill stores 1710's sponsors unlinked"
    client = LiveClient(numbers={1710})
    result = run(conn, store, client, at(DAY, 20))
    assert result is not None and result.status == "succeeded", result.errors
    assert result.counts["roster_members"] > 100
    # Decision 0102: the members the roster just loaded reach the stored sponsors, quietly,
    # whether or not the run fetched the bill again.
    assert count(conn, unlinked) < before
    assert not [e for e in events(conn, result.run_id) if "sponsor" in e[1]]
    cursor = load_cursor(conn, "wa-wslws", WA).value
    assert cursor["daily_on"] == DAY.isoformat() and cursor["reports"] == {}
    # Once a day: the next poll reads no roster.
    again = LiveClient(numbers={1710})
    run(conn, store, again, at(DAY, 20) + timedelta(minutes=2))
    assert not any("SponsorService" in u for u in again.urls)


# --- K-290: a roll call recheck stores nothing unless it changed, and is read once (0368) -------


def test_k290_a_waiting_roll_call_is_stored_only_when_it_changed_and_read_once(
    conn: Any, store: LocalRawStore
) -> None:
    """HB 1710 waits for a roll call. Before K-290 each recheck stored the GetRollCalls payload
    even when unchanged, and a changed one was fetched a second time with the bill: 4 requests
    and 4 stored objects for an unchanged recheck run, 10 and 10 for a changed one. Now an
    unchanged recheck stores nothing, and a changed one is fetched once."""
    import hashlib

    backfilled(conn, store)
    run(conn, store, LiveClient(), at(DAY, 20))  # commits the day's lines
    url = endpoints.roll_calls(BIENNIUM, 1710)
    sha = hashlib.sha256(LiveClient().get(url).body).hexdigest()
    old = (at(DAY, 20) - timedelta(hours=1)).isoformat()
    waiting = {"line_on": DAY.isoformat(), "sha": sha, "checked_at": old}
    patch_cursor(conn, votes={f"{BIENNIUM}/1710": waiting})

    client = LiveClient()
    quiet = run(conn, store, client, at(DAY, 20) + timedelta(minutes=12))
    assert quiet is not None and quiet.status == "succeeded", quiet.errors
    assert quiet.counts["votes_unchanged"] == 1 and fetched(client) == set()
    assert quiet.counts["requests"] == 4  # the three feeds and the roll calls
    stored = "select count(*) from ingest.raw_objects where run_id = %s"
    assert count(conn, stored, quiet.run_id) == 0

    patch_cursor(conn, votes={f"{BIENNIUM}/1710": {**waiting, "sha": "stale"}})
    client = LiveClient()
    moved = run(conn, store, client, at(DAY, 20) + timedelta(minutes=24))
    assert moved is not None and moved.status == "succeeded", moved.errors
    assert fetched(client) == {1710}
    assert client.urls.count(url) == 1
    assert moved.counts["requests"] == 3 + 6  # the feeds, then the bill's six payloads
    assert count(conn, stored, moved.run_id) == 6  # the bill's six parts
