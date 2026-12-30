"""K-108 Pennsylvania fast adapter against a scratch database (decision 0225).

Every file was recorded once from palegis.us on 2026-11-26 (tests/fixtures/pa_palegis). The
legislature keeps no copy of an earlier export or feed, so the "before" side of each pair is
made from the recorded files at runtime: the state of the morning of Wednesday, October 21, 2026
(8 AM Eastern), before that day's floor session. The Bill History XML loses every action entered
on or after that day (and the bills first entered after it), and each feed loses its items
published after it. No test calls a live source (rule 14).

Checked here: a first run of either runner is a silent backfill; the same export, or the same
feeds, twice write nothing, and an unchanged export name is a HEAD with no download; the pair
writes exactly the expected events; the House report's results alert once, and the Bill History
actions that later confirm them do not alert again; a roll call on a bill Kestrel lacks waits
for the bill; every stored roll call adds up; and a stopped backfill resumes as a backfill.
"""

from __future__ import annotations

import gzip
import io
import json
import re
import zipfile
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.pa_palegis import live as bills_runner
from kestrel_ingest.adapters.pa_palegis.live import run_live
from kestrel_ingest.adapters.pa_palegis.parse import (
    PA,
    REPORTS_RSS,
    SOURCE,
    VOTES_RSS,
    VOTES_SOURCE,
    history_url,
    roll_call_url,
)
from kestrel_ingest.adapters.pa_palegis.votes import run_votes
from kestrel_ingest.backfill.seed import ensure_state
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

PA_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pa_palegis"
CUTOFF = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)  # 8 AM Eastern, before the floor session
NOW = datetime(2026, 11, 26, 20, 0, tzinfo=UTC)
STAMP = "202611261932"
EARLY_STAMP = "202610210700"
REPORT_DAYS = ("20261021", "20261110", "20261119")


# --- the recorded files and the morning of October 21 --------------------------------------------


def read(name: str) -> bytes:
    body = (PA_FIXTURES / name).read_bytes()
    return gzip.decompress(body) if name.endswith(".gz") else body


def disposition(stamp: str) -> str:
    return f"Attachment;filename=PA-Bill-History-2025-RegularSession-{stamp}.zip"


def _history_xml() -> tuple[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(read("history.zip"))) as z:
        (name,) = z.namelist()
        return name, z.read(name)


def _zip(name: str, xml: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, xml)
    return buf.getvalue()


def _entered(action: bytes) -> date:
    m = re.search(rb"<date>(\d\d)/(\d\d)/(\d\d)</date>", action)
    assert m is not None
    return date(2000 + int(m[3]), int(m[1]), int(m[2]))


def history_before() -> bytes:
    """The export as it stood on the morning of October 21: later actions out, bills first
    entered later out, and each shortened bill's lastUpdate set back."""
    name, xml = _history_xml()
    cut = CUTOFF.date()

    def bill(m: re.Match[bytes]) -> bytes:
        block = m[0]
        actions = list(re.finditer(rb"\s*<action [^>]*>.*?</action>", block, re.S))
        kept = [a for a in actions if _entered(a[0]) < cut]
        if not kept:
            return b""
        if len(kept) == len(actions):
            return block
        tail = (
            block[: actions[0].start()] + b"".join(a[0] for a in kept) + block[actions[-1].end() :]
        )
        return re.sub(
            rb'lastUpdate="[^"]*"', b'lastUpdate="October 20, 2026 4:05:00 PM EDT"', tail, count=1
        )

    body = re.sub(rb"\t*<bill id=.*?</bill>\r?\n", bill, xml, flags=re.S)
    kept = len(re.findall(rb"<bill id=", body))
    body = re.sub(rb'totalDocuments="\d+"', f'totalDocuments="{kept}"'.encode(), body, count=1)
    return _zip(name, body)


def feed_before(body: bytes) -> bytes:
    """A feed with only the items published before the cutoff."""

    def item(m: re.Match[bytes]) -> bytes:
        found = re.search(rb"<pubDate>(.*?)</pubDate>", m[0])
        assert found is not None
        return m[0] if parsedate_to_datetime(found[1].decode()) < CUTOFF else b""

    return re.sub(rb"[ \t]*<item>.*?</item>\r?\n", item, body, flags=re.S)


def report_links() -> dict[str, str]:
    links = re.findall(rb"<link>(.*?)</link>", read("reports.xml"))
    out = {}
    for link in links[1:]:
        url = link.decode().replace("&amp;", "&")
        for day in REPORT_DAYS:
            if day in url or f"{day[:4]}-{day[4:6]}-{day[6:]}" in url:
                out[day] = url
    return out


def pages() -> dict[str, Recorded]:
    routes = {}
    for path in sorted((PA_FIXTURES / "roll-calls").glob("*.html.gz")):
        chamber, number = path.name.removesuffix(".html.gz").split("-")
        routes[roll_call_url(chamber, "2025_0", int(number))] = Recorded(
            read(f"roll-calls/{path.name}"), "text/html"
        )
    for day, url in report_links().items():
        routes[url] = Recorded(read(f"reports/{day}.html.gz"), "text/html")
    return routes


def bills_client(body: bytes, stamp: str) -> ReplayHttp:
    return ReplayHttp(
        {history_url("2025_0"): Recorded(body, "application/zip", disposition=disposition(stamp))}
    )


def votes_client(*, before: bool) -> ReplayHttp:
    feeds = {
        VOTES_RSS["H"]: "votes-h.xml",
        VOTES_RSS["S"]: "votes-s.xml",
        REPORTS_RSS: "reports.xml",
    }
    routes = pages()
    for url, name in feeds.items():
        body = read(name)
        routes[url] = Recorded(feed_before(body) if before else body, "application/xml")
    return ReplayHttp(routes)


# --- the database ---------------------------------------------------------------------------------


def seed(conn: Any) -> None:
    ensure_state(conn, "pa")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session', 'biennium',"
        " true, '2025-01-07', '2026-11-30') on conflict do nothing",
        (PA,),
    )
    conn.commit()


def ok(result: RunResult | None) -> RunResult:
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.errors == []
    return result


def bills_run(conn: Any, store: LocalRawStore, body: bytes, stamp: str, now: datetime) -> RunResult:
    return ok(run_live(conn, bills_client(body, stamp), store, now=now))


def votes_run(conn: Any, store: LocalRawStore, *, before: bool, now: datetime) -> RunResult:
    return ok(run_votes(conn, votes_client(before=before), store, now=now))


def morning(conn: Any, store: LocalRawStore) -> None:
    """Both runners' backfills on the morning of October 21."""
    seed(conn)
    assert_silent_backfill(conn, bills_run(conn, store, history_before(), EARLY_STAMP, CUTOFF))
    first = run_votes(conn, votes_client(before=True), store, now=CUTOFF)
    assert_silent_backfill(conn, first)


def cursor_of(conn: Any, adapter: str) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute("select cursor from ingest.cursors where adapter = %s", (adapter,))
    value = cur.fetchone()[0]
    conn.commit()
    return value if isinstance(value, dict) else json.loads(value)


def early_rows(conn: Any) -> list[tuple[str, str, str, str, bool]]:
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number, e.acted_on::text, e.family, e.status,"
        " e.announced from core.early_actions e join core.bills b on b.id = e.bill_id"
        " order by 1, 2"
    )
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out  # type: ignore[return-value]


def payloads(conn: Any, run_id: int, kind: str = "action.added") -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        "select e.payload from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " where e.run_id = %s and k.type = %s order by k.dedupe_key",
        (run_id, kind),
    )
    out = [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


# --- the bill runner ----------------------------------------------------------------------------


def test_the_first_bill_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    client = bills_client(read("history.zip"), STAMP)
    result = run_live(conn, client, store, now=NOW)
    assert_silent_backfill(conn, result)
    assert result is not None
    assert result.counts["bills_in_file"] == 8 and result.counts["changed"] == 8
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", PA) == 8
    # The zip was stored raw before it was parsed (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 1
    assert client.urls == [f"HEAD {history_url('2025_0')}", history_url("2025_0")]
    assert cursor_of(conn, SOURCE)["stamp"] == STAMP
    assert "backfill" not in cursor_of(conn, SOURCE)


def test_an_unchanged_export_is_a_head_and_nothing_else(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    bills_run(conn, store, read("history.zip"), STAMP, NOW)
    raws = count(conn, "select count(*) from ingest.raw_objects")
    client = bills_client(read("history.zip"), STAMP)
    again = ok(run_live(conn, client, store, now=NOW + timedelta(minutes=5)))
    assert_idempotent(conn, again)
    assert client.urls == [f"HEAD {history_url('2025_0')}"]
    # A new name on the same bytes: one download, compared, and nothing stored.
    renamed = bills_run(conn, store, read("history.zip"), "202611262032", NOW + timedelta(hours=1))
    assert_idempotent(conn, renamed)
    assert renamed.counts["unchanged"] == 1
    assert count(conn, "select count(*) from ingest.raw_objects") == raws
    assert cursor_of(conn, SOURCE)["stamp"] == "202611262032"


def test_the_same_bills_in_a_new_export_write_nothing(conn: Any, store: LocalRawStore) -> None:
    """New bytes with no bill's lastUpdate changed: stored raw, and no bill is written."""
    seed(conn)
    bills_run(conn, store, read("history.zip"), STAMP, NOW)
    name, xml = _history_xml()
    later = xml.replace(b"7:30:19 PM EST", b"8:30:19 PM EST")
    result = bills_run(conn, store, _zip(name, later), "202611262032", NOW + timedelta(hours=1))
    assert_idempotent(conn, result)
    assert result.counts["bills_updated"] == 0


def test_a_stopped_backfill_resumes_as_a_backfill(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    monkeypatch.setattr(bills_runner, "BACKFILL_CHUNK", 3)
    real = bills_runner.commit_snapshot
    calls = {"n": 0}

    def stop_after_four(*args: Any, **kw: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 5:
            raise KeyboardInterrupt  # the process is stopped mid-run
        return real(*args, **kw)

    monkeypatch.setattr(bills_runner, "commit_snapshot", stop_after_four)
    with pytest.raises(KeyboardInterrupt):
        run_live(conn, bills_client(read("history.zip"), STAMP), store, now=NOW)
    conn.rollback()
    saved = cursor_of(conn, SOURCE)
    assert saved["backfill"] is True and len(saved["updated"]) == 3
    monkeypatch.setattr(bills_runner, "commit_snapshot", real)
    # The same export name: still read, because the backfill is open.
    result = run_live(conn, bills_client(read("history.zip"), STAMP), store, now=NOW)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["bills_updated"] == 5
    assert "backfill" not in cursor_of(conn, SOURCE)


# --- the pair: October 21 morning, then November 26 ---------------------------------------------


def test_the_pair_writes_exactly_the_expected_events(conn: Any, store: LocalRawStore) -> None:
    morning(conn, store)
    # 1. The votes runner: new roll calls, and the House reports of Oct. 21, Nov. 10, and Nov. 19.
    votes = votes_run(conn, store, before=False, now=NOW)
    assert_changes(
        conn,
        votes,
        [
            ("HB 1827", "action.added"),  # Oct. 21 report: final passage, 148-55
            ("HB 1827", "vote.recorded"),  # roll call 1576
            ("HB 69", "action.added"),  # Oct. 21 report: concurrence, 203-0
            ("HB 69", "vote.recorded"),
            ("HR 138", "action.added"),  # Oct. 21 report: adopted, 197-6
            ("HR 138", "vote.recorded"),
            ("HR 654", "action.added"),  # Nov. 10 report: adopted, "202-0"
            ("HR 654", "vote.recorded"),  # roll call 1625: 200-2
            ("HR 659", "vote.recorded"),  # Nov. 9: suspend the rules, then adopt
            ("HR 659", "vote.recorded"),
            ("SB 1273", "vote.recorded"),  # Senate, Nov. 17
            ("SB 481", "vote.recorded"),  # Senate concurrence, Nov. 17
        ],
    )
    hints = payloads(conn, votes.run_id)
    assert {p["source_label"] for p in hints} == {"PA House Daily Session Update"}
    assert all(p["official"] is False for p in hints)
    assert votes.counts["no_measure"] == 6  # master roll calls and journals: not fetched
    assert cursor_of(conn, VOTES_SOURCE)["pending"] == {}
    # 2. The bill runner: the actions since. The three results the report had right are
    # confirmed and not announced again; HR 654's tally ("202-0" in the report, 200-2 in the
    # record) gets exactly one correction.
    bills = bills_run(conn, store, read("history.zip"), STAMP, NOW)
    added = payloads(conn, bills.run_id)
    texts = [p["description"] for p in added]
    for tally in ("(148-55)", "(203-0)", "(197-6)"):
        assert not any(
            t.endswith(tally) and t.startswith(("Third", "House", "Adopted, Oct")) for t in texts
        )
    (correction,) = [p for p in added if "corrects" in p]
    assert correction["identifier"] == "HR 654"
    assert correction["description"] == "Adopted, Nov. 10, 2026 (200-2)"
    assert correction["corrects"]["source_label"] == "PA House Daily Session Update"
    assert correction["corrects"]["description"].endswith("202-0")
    assert early_rows(conn) == [
        ("HB 1827", "2026-10-21", "final", "confirmed", True),
        ("HB 69", "2026-10-21", "concur", "confirmed", True),
        ("HR 138", "2026-10-21", "final", "confirmed", True),
        ("HR 654", "2026-11-10", "final", "corrected", True),
    ]
    # The other new actions still alert, dated by their own text (rule 7).
    assert "Approved by the Governor, Nov. 23, 2026" in texts
    assert "Adopted, Nov. 9, 2026 (203-0)" in texts  # HR 659: no report named it
    assert "Referred to BANKING AND INSURANCE, Oct. 27, 2026" in texts
    assert not any(t.startswith("(Remarks see") for t in texts)
    events = run_events(conn, bills.run_id)
    assert ("HB 1827", "stage.changed") in events  # the stage comes from the official record
    assert {e[1] for e in events} == {"action.added", "stage.changed", "bill.enacted"}
    assert sorted(b for b, t in events if t == "bill.enacted") == ["HB 69", "SB 1273", "SB 481"]
    assert len(added) == 27
    # 3. Both again: nothing.
    later = NOW + timedelta(minutes=5)
    assert_idempotent(conn, bills_run(conn, store, read("history.zip"), STAMP, later))
    again = votes_run(conn, store, before=False, now=later)
    assert_idempotent(conn, again)
    assert again.counts["feeds_unchanged"] == 3


def test_a_roll_call_waits_for_its_bill(conn: Any, store: LocalRawStore) -> None:
    """A resolution offered and adopted between two bill runs: its roll call is written once
    the bill runner brings the bill, with no request for the page before then."""
    seed(conn)
    name, xml = _history_xml()
    without = re.sub(rb'\t*<bill id="20250HR0654".*?</bill>\r?\n', b"", xml, flags=re.S)
    without = re.sub(rb'totalDocuments="\d+"', b'totalDocuments="7"', without, count=1)
    bills_run(conn, store, _zip(name, without), EARLY_STAMP, NOW)
    run_votes(conn, votes_client(before=False), store, now=NOW)  # the backfill
    hr654 = roll_call_url("H", "2025_0", 1625)
    client = votes_client(before=False)
    waiting = ok(run_votes(conn, client, store, now=NOW))
    assert waiting.counts["waiting_for_bill"] == 1
    assert hr654 not in client.urls
    assert list(cursor_of(conn, VOTES_SOURCE)["pending"]) == ["2025_0/H/1625"]
    arrived = bills_run(conn, store, read("history.zip"), STAMP, NOW + timedelta(minutes=2))
    assert ("HR 654", "bill.introduced") in run_events(conn, arrived.run_id)
    # A roll call first seen by the backfill is history: written, with no event.
    written = ok(run_votes(conn, votes_client(before=False), store, now=NOW + timedelta(minutes=5)))
    assert written.counts["roll_calls"] == 1
    assert_idempotent(conn, written)
    assert cursor_of(conn, VOTES_SOURCE)["pending"] == {}
    assert (
        count(
            conn,
            "select count(*) from core.votes v join core.bills b on b.id = v.bill_id"
            " where b.bill_type = 'HR' and b.base_number = 654",
        )
        == 1
    )


def test_a_waiting_roll_call_gives_up_after_three_days(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    name, xml = _history_xml()
    without = re.sub(rb'\t*<bill id="20250HR0654".*?</bill>\r?\n', b"", xml, flags=re.S)
    without = re.sub(rb'totalDocuments="\d+"', b'totalDocuments="7"', without, count=1)
    bills_run(conn, store, _zip(name, without), EARLY_STAMP, NOW)
    run_votes(conn, votes_client(before=False), store, now=NOW)
    late = run_votes(conn, votes_client(before=False), store, now=NOW + timedelta(days=4))
    assert late is not None and late.errors == [
        {"ref": "2025_0/H/1625", "error": "its bill never arrived"}
    ]
    assert cursor_of(conn, VOTES_SOURCE)["pending"] == {}
    assert 1625 in cursor_of(conn, VOTES_SOURCE)["done"]["2025_0/H"]


def test_every_stored_roll_call_adds_up(conn: Any, store: LocalRawStore) -> None:
    """Vote sums (AGENTS.md section 6), on what the runners stored."""
    seed(conn)
    bills_run(conn, store, read("history.zip"), STAMP, NOW)
    votes_run(conn, store, before=False, now=NOW)
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.reported_counts, count(c.*) filter (where c.position = 'aye'),"
        " count(c.*) filter (where c.position = 'nay'),"
        " count(c.*) filter (where c.position = 'not_voting'),"
        " count(c.*) filter (where c.position = 'excused')"
        " from core.votes v left join core.vote_casts c on c.vote_id = v.id"
        " group by v.id, v.reported_counts"
    )
    rows = cur.fetchall()
    conn.commit()
    assert len(rows) == 12
    for _, counts, aye, nay, nv, exc in rows:
        counts = counts if isinstance(counts, dict) else json.loads(counts)
        assert (counts.get("yea"), counts.get("nay")) == (aye, nay)
        assert counts.get("not voting", 0) == nv and counts.get("excused", 0) == exc


def test_the_first_votes_run_notes_reports_without_reading_them(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    bills_run(conn, store, read("history.zip"), STAMP, NOW)
    client = votes_client(before=False)
    result = run_votes(conn, client, store, now=NOW)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["reports_noted"] == 6
    assert not any(url in client.urls for url in report_links().values())
    assert early_rows(conn) == []
    # Every roll call on a measure was written as history; no roll call is left waiting.
    assert cursor_of(conn, VOTES_SOURCE)["pending"] == {}
    assert "backfill" not in cursor_of(conn, VOTES_SOURCE)
