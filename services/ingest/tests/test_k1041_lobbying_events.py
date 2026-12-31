"""K-1041 (decision 0911): lobbying within minutes, and alerts on tracked bills.

From recorded fixtures only (rule 14): the K-245 PDC pages, the K-246 LDA pages, and the K-1041
probe answers in fixtures/k1041 (recorded once on 2026-12-24, one request a second or slower).

- The PDC relink follows only the (org, month) pairs a run touched, and gives the full pass's rows.
- `lobbying.reported`: a new report naming a bill first in its session; none on a backfill, a first
  load, a repair, a relink of old reports, or an amendment (rule 5). One per bill per day.
- `testimony.added`: organizations newly signed in, or with a new position; names only of
  organizations, individuals as counts (rule 11).
- The 10-minute poll: a probe that finds nothing writes no run row and makes one or two requests.
"""

from __future__ import annotations

import copy
import gzip
import json
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import lobby_poll
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import US, ensure_congress, ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import events, lda, live, pdc, record, store
from kestrel_ingest.orgs import OrgMatcher
from kestrel_ingest.testimony.store import ItemRecord, OrgRow, write_item
from test_k07_live_db import DB, HOST, admin_sql
from test_k245_pdc_lobbying import FIXTURES as PDC_FIX
from test_k245_pdc_lobbying import Site, all_rows, named_bills, seed_bills, seed_registrations
from test_k246_lda import JUMP, FakeClient, trimmed

from scripts.testing import scratch_db as scratch_dbs

K1041 = Path(__file__).parent / "fixtures" / "k1041"
MANIFEST = json.loads((K1041 / "manifest.json").read_text())


def _db() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def wa() -> Iterator[Any]:
    for c in _db():
        ensure_state(c, "wa")
        c.commit()
        yield c


def seed_hr3633(c: Any) -> None:
    session = ensure_congress(c, 119)
    run_id = one(c, "insert into ingest.runs (adapter, jurisdiction_id, kind, status,"
                    " code_version) values ('seed', %s, 'backfill', 'succeeded', 't')"
                    " returning id", US)  # fmt: skip
    c.cursor().execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
        " identifier, title, stage, content_hash, changed_at, last_run_id)"
        " values (%s, %s, 'HR', 3633, 'H.R. 3633', 'CLARITY Act', 'introduced', 'x',"
        " now(), %s)",
        (US, session, run_id),
    )
    c.commit()


@pytest.fixture
def us() -> Iterator[Any]:
    for c in _db():
        seed_hr3633(c)
        yield c


@pytest.fixture
def raw(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def fetch(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


def lobbying_events(conn: Any) -> list[tuple[str, str, dict[str, Any]]]:
    out = []
    for ident, key, payload in fetch(
        conn,
        "select b.identifier, k.dedupe_key, e.payload from core.bill_events e"
        " join core.event_keys k on k.id = e.event_id join core.bills b on b.id = e.bill_id"
        " where e.type = 'lobbying.reported' order by 1",
    ):
        out.append((ident, key, payload if isinstance(payload, dict) else json.loads(payload)))
    return out


# --- Washington: the scoped relink and its events ----------------------------------------------

SOURCE_REPORT = 2075601  # a 2.0 report of March 2026 naming SB 5808, 5993, 6210 and 6346


def report_row(report_id: int) -> dict[str, Any]:
    return copy.deepcopy(next(r for r in all_rows(pdc.REPORTS) if int(r["id"]) == report_id))


def cloned(new_id: int, *, month: str = "04", bills: dict[str, str] | None = None,
           amends: int | None = None) -> dict[str, Any]:  # fmt: skip
    """The source report as a new filing: another month (a new report key), other bill numbers."""
    row = report_row(SOURCE_REPORT)
    text = (
        row["report_data"]
        if isinstance(row["report_data"], str)
        else json.dumps(row["report_data"])
    )
    if month != "03":
        last = {"04": "30", "05": "31"}[month]
        text = text.replace("2026-03-01", f"2026-{month}-01").replace(
            "2026-03-31", f"2026-{month}-{last}"
        )
        for k in ("report_from", "report_through"):
            if row.get(k):
                row[k] = str(row[k]).replace("2026-03", f"2026-{month}")
    for old, new in (bills or {}).items():
        text = text.replace(f'"{old}"', f'"{new}"').replace(old, new)
    row.update(id=str(new_id), report_data=text)
    if row.get("url"):
        row["url"] = str(row["url"]).replace(str(SOURCE_REPORT), str(new_id))
    row.pop("amended_by_report", None)
    if amends is not None:
        row.update(origin="L2 AMENDED", amends_report=str(amends))
    return row


def backfilled(conn: Any, raw: DirStore, bills: list[int]) -> live.Run:
    seed_registrations(conn, raw)
    seed_bills(conn, bills)
    run = live.run_once(conn, Site(), raw, floor=record.FLOOR, page_size=record.PAGE_SIZE)
    assert run.kind == "backfill" and not run.errors, run.errors
    return run


def live_run(conn: Any, raw: DirStore, rows: list[dict[str, Any]], **kw: Any) -> live.Run:
    run = live.run_once(conn, Site(reports=rows), raw, page_size=record.PAGE_SIZE, **kw)
    assert run.kind == "live" and not run.errors, run.errors
    return run


def links(conn: Any) -> list[tuple[Any, ...]]:
    return fetch(conn, "select org_id::text, bill_id::text, period_start, via, evidence::text"
                       " from core.lobby_bill_links order by 1, 2, 3")  # fmt: skip


def test_a_first_load_writes_no_lobbying_event(wa: Any, raw: DirStore) -> None:
    backfilled(wa, raw, named_bills())
    assert one(wa, "select count(*) from core.lobby_bill_links") > 0
    assert one(wa, "select count(*) from core.bill_events") == 0


def test_the_scoped_relink_gives_the_full_passes_rows(wa: Any, raw: DirStore) -> None:
    backfilled(wa, raw, [*named_bills(), 5809])
    full_before = links(wa)
    # A live run with one new report: the relink reads only that report's (org, month) pairs.
    run = live_run(wa, raw, [cloned(9_000_001, bills={"5808": "5809"})], full=False)
    assert "full_relink" not in run.counts
    assert run.counts["report_rows_added"] >= 1
    assert run.counts["bill_links"] < len(full_before)  # it did not read every report
    scoped = links(wa)
    assert len(scoped) > len(full_before)
    # The full pass over the same rows changes nothing: the scoped result equals it.
    cur = wa.cursor()
    counts = store.link_bills(cur, None, None)
    wa.commit()
    assert (counts["bill_links_written"], counts["bill_links_dropped"]) == (0, 0)
    assert links(wa) == scoped
    # And an amendment that drops a bill: the scoped pass drops that link as the full one would.
    live_run(wa, raw, [cloned(9_000_002, bills={"5808": "1"}, amends=9_000_001)], full=False)
    scoped = links(wa)
    counts = store.link_bills(wa.cursor(), None, None)
    wa.commit()
    assert (counts["bill_links_written"], counts["bill_links_dropped"]) == (0, 0)
    assert links(wa) == scoped


def test_a_new_report_naming_a_bill_first_records_one_event(wa: Any, raw: DirStore) -> None:
    backfilled(wa, raw, [*named_bills(), 5809])
    run = live_run(wa, raw, [cloned(9_000_001, bills={"5808": "5809"})], full=False)
    got = lobbying_events(wa)
    # SB 5993, 6210 and 6346 the organization had already named this biennium: no event.
    assert [g[0] for g in got] == ["SB 5809"], got
    ident, key, payload = got[0]
    today = one(wa, "select (now() at time zone 'America/Los_Angeles')::date::text")
    assert key == f"lobbying:{today}"
    assert payload["orgCount"] == 1 and len(payload["orgs"]) == 1
    org = payload["orgs"][0]
    assert org["kind"] == "report" and "/l2-report/9000001" in org["url"]
    assert payload["source"] == "pdc" and "position" not in org  # the PDC states no position
    # Rule 11 and the task: no lobbyist's name in the event.
    lobbyist = report_row(SOURCE_REPORT)["filer_name"]
    assert lobbyist and lobbyist not in json.dumps(payload)
    assert run.counts["lobbying_events"] == 1
    # A filing is no act of the legislature: no occurred_on, so pages show the detection time.
    sql = "select occurred_on from core.bill_events where type = 'lobbying.reported'"
    assert one(wa, sql) is None
    # Written through pipeline/commit.py, so the dispatcher's match job is queued with it.
    assert one(wa, "select count(*) from ingest.jobs where kind = 'match_event'") == 1
    # The same pages again: nothing new.
    again = live_run(wa, raw, [cloned(9_000_001, bills={"5808": "5809"})], full=False)
    assert again.counts["lobbying_events"] == 0 and len(lobbying_events(wa)) == 1


def test_an_amendment_of_a_known_report_records_none(wa: Any, raw: DirStore) -> None:
    backfilled(wa, raw, [*named_bills(), 5810])
    # The March report amended: it now names SB 5810, which the organization never named.
    live_run(wa, raw, [cloned(9_000_003, month="03", bills={"5808": "5810"},
                              amends=SOURCE_REPORT)], full=False)  # fmt: skip
    assert lobbying_events(wa) == []
    # A new amended filing under a new key is an amendment too.
    live_run(wa, raw, [cloned(9_000_004, month="04", bills={"5808": "5810"},
                              amends=SOURCE_REPORT)], full=False)  # fmt: skip
    assert lobbying_events(wa) == []


def test_a_relink_of_old_reports_and_the_repair_record_none(wa: Any, raw: DirStore) -> None:
    numbers = named_bills()
    backfilled(wa, raw, numbers[:-1])
    seed_bills(wa, numbers[-1:])  # the bill arrives after its reports
    run = live_run(wa, raw, [], full=True)  # the daily repair links it
    assert run.counts["full_relink"] == 1 and run.counts["bill_links_written"] >= 1
    assert one(wa, "select count(*) from core.bill_events") == 0


def test_the_full_relink_runs_once_a_day(wa: Any, raw: DirStore) -> None:
    backfilled(wa, raw, named_bills())
    assert "full_relink" not in live_run(wa, raw, []).counts  # the backfill was a full pass
    wa.cursor().execute(
        "update ingest.cursors set cursor = jsonb_build_object('full_at',"
        " now() - interval '21 hours') where adapter = %s",
        (live.FULL_CURSOR,),
    )
    wa.commit()
    assert live_run(wa, raw, []).counts["full_relink"] == 1
    assert "full_relink" not in live_run(wa, raw, []).counts


# --- grouping --------------------------------------------------------------------------------


def run_row(conn: Any, kind: str = "live", jurisdiction: str = WA) -> int:
    return int(one(conn, "insert into ingest.runs (adapter, jurisdiction_id, kind, status,"
                         " code_version) values ('t', %s, %s, 'running', 't') returning id",
                   jurisdiction, kind))  # fmt: skip


def orgs(conn: Any, n: int) -> list[tuple[str, str]]:
    cur = conn.cursor()
    out = []
    for i in range(n):
        name = f"Organization {i:02d}"
        cur.execute("insert into core.orgs (name, normalized_name) values (%s, %s) returning id",
                    (name, name.lower()))  # fmt: skip
        out.append((str(cur.fetchone()[0]), name))
    conn.commit()
    return out


def test_one_event_per_bill_per_day_naming_ten_then_a_count(wa: Any) -> None:
    seed_bills(wa, [1001])
    bill = str(one(wa, "select id from core.bills"))
    made = orgs(wa, 13)
    cur = wa.cursor()
    first = [events.Named(bill, o, n, "report", f"https://x/{i}") for i, (o, n) in
             enumerate(made[:4])]  # fmt: skip
    assert events.record_lobbying(cur, first, "pdc", run_row(wa))["lobbying_events"] == 1
    later = [events.Named(bill, o, n, "report") for o, n in made[2:]]
    got = events.record_lobbying(cur, later, "pdc", run_row(wa))
    wa.commit()
    assert got == {"lobbying_events": 0, "lobbying_events_extended": 1}
    ((ident, _, payload),) = lobbying_events(wa)
    assert payload["orgCount"] == 13 and len(payload["orgs"]) == events.MAX_ORGS
    assert [o["name"] for o in payload["orgs"]] == [n for _, n in made[:10]]
    assert one(wa, "select count(*) from core.event_keys where type = 'lobbying.reported'") == 1


def test_a_backfill_run_records_nothing_even_when_asked(wa: Any) -> None:
    seed_bills(wa, [1001])
    bill = str(one(wa, "select id from core.bills"))
    ((o, n),) = orgs(wa, 1)
    found = [events.Named(bill, o, n, "report")]
    assert events.record_lobbying(wa.cursor(), found, "pdc", run_row(wa, "backfill")) == {
        "lobbying_events": 0, "lobbying_events_extended": 0}  # fmt: skip
    assert one(wa, "select count(*) from core.bill_events") == 0


# --- Congress ----------------------------------------------------------------------------------


def lda_page(conn: Any, raw: DirStore, body: bytes) -> lda.Run:
    run = lda.Run(conn, lda.ADAPTER, "live", US)
    loader = lda.Loader(conn, run, FakeClient({"u": body}), raw)
    loader.page("u")
    run.finish(None)
    conn.commit()
    return run


def other_client(filing_type: str = "Q4", *, amendment_of: dict[str, Any] | None = None) -> bytes:
    """The Q4 report of JUMP filed for a new client: an organization new to H.R. 3633."""
    data = json.loads(JUMP)
    q = copy.deepcopy(amendment_of or next(r for r in data["results"] if r["filing_type"] == "Q4"))
    q.update(filing_uuid=str(uuid.uuid4()), filing_type=filing_type)
    q["client"] = {**q["client"], "id": 999_001, "client_id": 999_001,
                   "name": "Newcomer Advocacy Coalition"}  # fmt: skip
    data["results"] = [q]
    return json.dumps(data).encode()


def test_lda_a_new_client_naming_a_bill_records_lobbying_reported(us: Any, raw: DirStore) -> None:
    run = lda.run_all(us, FakeClient({lda.year_url(2025, 1): trimmed(JUMP, 4)}), raw, hours=1,
                      years=[2025], now=datetime(2026, 11, 28, 12, tzinfo=UTC))  # fmt: skip
    assert one(us, "select count(*) from core.bill_events") == 0  # the backfill
    assert [r.kind for r in run] == ["live", "backfill"]
    body = other_client()
    page = lda_page(us, raw, body)
    assert page.counts["added"] == 1 and page.counts["lobbying_events"] == 1
    ((ident, _, payload),) = lobbying_events(us)
    assert ident == "H.R. 3633" and payload["source"] == "lda"
    assert [o["name"] for o in payload["orgs"]] == ["Newcomer Advocacy Coalition"]
    assert payload["orgs"][0]["url"].startswith("https://lda.gov/")
    names = {
        lb["lobbyist"]["last_name"]
        for a in json.loads(body)["results"][0]["lobbying_activities"]
        for lb in a["lobbyists"]
        if lb["lobbyist"].get("last_name")
    }
    assert names and not any(n in json.dumps(payload) for n in names)  # no lobbyist named
    # The same page again writes nothing; an amendment of that report records nothing.
    assert lda_page(us, raw, body).counts["lobbying_events"] == 0
    q = json.loads(body)["results"][0]
    amended = other_client("4A", amendment_of=q)
    assert lda_page(us, raw, amended).counts["lobbying_events"] == 0
    assert len(lobbying_events(us)) == 1


def test_lda_the_same_organization_naming_a_bill_again_records_none(us: Any, raw: DirStore) -> None:
    lda.run_all(us, FakeClient({lda.year_url(2025, 1): trimmed(JUMP, 3)}), raw, hours=1,
                years=[2025], now=datetime(2026, 11, 28, 12, tzinfo=UTC))  # fmt: skip
    run = lda_page(us, raw, JUMP)  # the Q4 of a client that named H.R. 3633 before
    assert run.counts["added"] == 1 and run.counts["lobbying_events"] == 0
    assert one(us, "select count(*) from core.bill_events") == 0


# --- committee sign-ins ------------------------------------------------------------------------


def hearing_record(conn: Any, org_rows: tuple[OrgRow, ...]) -> ItemRecord:
    session = one(conn, "select id from core.sessions limit 1")
    bill = one(conn, "select id from core.bills limit 1")
    chamber = one(conn, "select id from core.chambers where jurisdiction_id = %s limit 1", WA)
    return ItemRecord(
        hearing_key="t/hearing/1", jurisdiction_id=WA, session_id=str(session),
        chamber_id=str(chamber), committee="Ways and Means",
        starts_at=datetime(2026, 2, 3, 8, tzinfo=UTC), item_key="1001", bill_id=str(bill),
        orgs=org_rows, individuals=(("pro", "position_only", 12), ("con", "testify", 3)),
    )  # fmt: skip


def write(conn: Any, rec: ItemRecord, source: str | None) -> Counter[str]:
    cur = conn.cursor()
    out = write_item(cur, OrgMatcher("t"), rec, [], raw_object_id=None,
                     run_id=run_row(conn), events_source=source)  # fmt: skip
    conn.commit()
    return out


def signin_events(conn: Any) -> list[dict[str, Any]]:
    return [p if isinstance(p, dict) else json.loads(p) for (p,) in fetch(
        conn, "select payload from core.bill_events where type = 'testimony.added'")]  # fmt: skip


def test_sign_ins_record_testimony_added_with_counts_only(wa: Any) -> None:
    seed_bills(wa, [1001])
    a = OrgRow("Washington Farm Bureau", "washington farm bureau", "con", "testify", 2)
    b = OrgRow("Sierra Club", "sierra club", "pro", "position_only", 1)
    write(wa, hearing_record(wa, (a,)), None)  # a first read: no event (rule 5)
    assert signin_events(wa) == []
    got = write(wa, hearing_record(wa, (a, b)), "tx-witness")
    assert got["testimony_events_added"] == 1
    (p,) = signin_events(wa)
    assert [(o["name"], o["position"], o["people"]) for o in p["orgs"]] == [
        ("Sierra Club", "pro", 1)]  # fmt: skip
    assert p["individuals"] == {"pro": 12, "con": 3} and p["committee"] == "Ways and Means"
    # The same list again: nothing. A changed position: the day's event names it.
    assert not write(wa, hearing_record(wa, (a, b)), "tx-witness")["testimony_events_added"]
    b2 = OrgRow("Sierra Club", "sierra club", "con", "position_only", 1)
    assert write(wa, hearing_record(wa, (a, b2)), "tx-witness")["testimony_events_extended"] == 1
    (p,) = signin_events(wa)
    assert [(o["name"], o["position"]) for o in p["orgs"]] == [("Sierra Club", "con")]
    assert one(wa, "select count(*) from core.event_keys where type = 'testimony.added'") == 1


# --- the 10-minute poll ------------------------------------------------------------------------


class ProbeClient:
    def __init__(self, answers: dict[str, bytes], status: int = 200) -> None:
        self.answers, self.status, self.asked = answers, status, []

    def get(self, url: str, **_: Any) -> Response:
        self.asked.append(url)
        return Response(url, self.status, "application/json", self.answers.get(url, b"[]"))


def recorded(name: str) -> tuple[str, bytes]:
    return MANIFEST[name], (K1041 / name).read_bytes()


def test_the_probe_urls_are_the_recorded_ones() -> None:
    for ds in lobby_poll.POLL_DATASETS:
        assert lobby_poll.pdc_max_url(ds) == MANIFEST[f"pdc-max-{ds}.json"]
    assert lda.posted_url(datetime(2026, 12, 31, tzinfo=UTC), 1) == MANIFEST["lda-posted-none.json"]


def test_an_unchanged_pdc_probe_writes_no_run_row(wa: Any, raw: DirStore) -> None:
    backfilled(wa, raw, [])
    live_run(wa, raw, [])  # a run within the last hour
    answers = dict(recorded(f"pdc-max-{ds}.json") for ds in lobby_poll.POLL_DATASETS)
    # The stored cursor is newer than the recorded maxima (as after a run that read them).
    wa.cursor().execute(
        "update ingest.cursors set cursor = jsonb_set(jsonb_set(cursor, '{datasets,nuwx-ay5h}',"
        " '\"2026-12-24T00:00:00.000Z\"'), '{datasets,xhn7-64im}', '\"2026-12-24T06:00:00.000Z\"')"
        " where adapter = 'wa-pdc'"
    )
    wa.commit()
    runs = one(wa, "select count(*) from ingest.runs")
    raws = one(wa, "select count(*) from ingest.raw_objects")
    client = ProbeClient(answers)
    assert lobby_poll.poll_pdc(wa, client, raw) is lobby_poll.UNCHANGED
    assert len(client.asked) == 2
    assert (one(wa, "select count(*) from ingest.runs"), one(
        wa, "select count(*) from ingest.raw_objects")) == (runs, raws)  # fmt: skip


def test_a_newer_pdc_row_runs_a_live_read_of_two_datasets(wa: Any, raw: DirStore) -> None:
    backfilled(wa, raw, [*named_bills(), 5809])
    live_run(wa, raw, [])
    answers = dict(recorded(f"pdc-max-{ds}.json") for ds in lobby_poll.POLL_DATASETS)
    wa.cursor().execute("update ingest.cursors set cursor = jsonb_set(cursor,"
                        " '{datasets,nuwx-ay5h}', '\"2026-12-01T00:00:00.000Z\"')"
                        " where adapter = 'wa-pdc'")  # fmt: skip
    wa.commit()
    site = Site(reports=[cloned(9_000_001, bills={"5808": "5809"})])

    class Both:
        def get(self, url: str, **kw: Any) -> Response:
            if "max(" in url or "max%28" in url:
                return ProbeClient(answers).get(url)
            return site.get(url, **kw)

    done = lobby_poll.poll_pdc(wa, Both(), raw)
    line = done.line
    assert line.startswith("run ") and "'lobbying_events': 1" in line
    assert done.rollup == (WA, pdc.SOURCE)  # rolled up once the source is free
    assert not any(pdc.EMPLOYERS in u for u in site.calls)  # the L-3 totals stay daily
    assert "full_relink" not in line


def test_an_empty_lda_probe_is_one_request_and_no_run_row(us: Any, raw: DirStore) -> None:
    lda.run_all(us, FakeClient({}), raw, hours=0, years=[2025],
                now=datetime(2026, 12, 31, tzinfo=UTC))  # fmt: skip
    runs = one(us, "select count(*) from ingest.runs")
    url, body = recorded("lda-posted-none.json")
    client = ProbeClient({url: body})
    assert lobby_poll.poll_lda(us, client, raw) is lobby_poll.UNCHANGED
    assert client.asked == [url]
    assert one(us, "select count(*) from ingest.runs") == runs


HELD = datetime.fromisoformat("2026-12-24T14:53:21-05:00")


def test_the_lda_filing_already_held_is_no_change(us: Any, raw: DirStore, tmp_path: Path) -> None:
    """K-1097: the filter includes the second it names, so an idle LDA.gov answers with the newest
    filing Kestrel holds (recorded on 2026-12-26 with production's own posted_through)."""
    lda.run_all(us, FakeClient({}), raw, hours=0, years=[2025], now=HELD)
    counted = "select (select count(*) from ingest.runs), (select count(*) from ingest.raw_objects)"
    before = fetch(us, counted)
    url, body = recorded("lda-posted-held.json")
    assert [r["dt_posted"] for r in json.loads(body)["results"]] == [HELD.isoformat()]
    client = ProbeClient({url: body})
    unused = tmp_path / "unused"
    assert lobby_poll.poll_lda(us, client, DirStore(unused)) is lobby_poll.UNCHANGED
    assert client.asked == [url]
    assert fetch(us, counted) == before and not list(unused.rglob("*"))


def lda_answer(*posted: Any, count: int | None = None) -> bytes:
    """The recorded answer with these posting times."""
    data = json.loads(recorded("lda-posted-held.json")[1])
    data["results"] = [{**data["results"][0], "dt_posted": at} for at in posted]
    data["count"] = len(posted) if count is None else count
    return json.dumps(data).encode()


@pytest.mark.parametrize(
    "body",
    [
        lda_answer("2026-12-24T14:53:21-05:00", "2026-12-24T14:53:22-05:00"),  # one newer
        lda_answer("2026-12-24T14:53:21-05:00", count=26),  # more than the page holds
        lda_answer("yesterday"),
        lda_answer(None),
        lda_answer("2026-12-24T14:53:21"),  # no time zone
        b'{"count": 1}',
        b'{"count": 1, "results": null}',
        b"[]",
    ],
    ids=["newer", "over-a-page", "unreadable", "no-time", "no-zone", "no-results", "null", "list"],
)
def test_any_doubt_about_the_lda_answer_is_a_run(us: Any, raw: DirStore, body: bytes) -> None:
    lda.run_all(us, FakeClient({}), raw, hours=0, years=[2025], now=HELD)
    runs = one(us, "select count(*) from ingest.runs")
    client = ProbeClient({lda.posted_url(HELD, 1): body})
    assert lobby_poll.poll_lda(us, client, raw) is not lobby_poll.UNCHANGED
    assert one(us, "select count(*) from ingest.runs") == runs + 1


def test_a_poll_never_starts_a_first_load(wa: Any, raw: DirStore) -> None:
    client = ProbeClient({})
    assert lobby_poll.poll_pdc(wa, client, raw) is lobby_poll.FIRST_LOAD
    assert client.asked == [] and one(wa, "select count(*) from ingest.runs") == 0


def test_the_recorded_lda_probe_counts_new_filings() -> None:
    url, body = recorded("lda-posted-recent.json")
    assert json.loads(body)["count"] > 0
    assert not lobby_poll.lda_unchanged(ProbeClient({url: body}),
                                        datetime(2026, 12, 23, 18, tzinfo=UTC))  # fmt: skip


def test_the_pdc_fixtures_are_gzip() -> None:  # the K-245 pages these tests reuse
    assert gzip.decompress((PDC_FIX / "nuwx-ay5h-0.json.gz").read_bytes())[:1] == b"["


# --- the words and the link ------------------------------------------------------------------


def _line(type_: str, payload: dict[str, Any]) -> Any:
    from kestrel_ingest.alerts import message

    return message.EventLine(7, type_, payload, None, datetime(2026, 12, 24, 18, tzinfo=UTC), None)


@pytest.mark.skipif(
    not (
        Path(__file__).resolve().parents[3] / "services/ingest/src/kestrel_ingest/alerts"
    ).exists(),
    reason="open-core mode: requires alerts module",
)
def test_the_alert_words_name_organizations_and_counts_only() -> None:
    from zoneinfo import ZoneInfo

    from kestrel_ingest.alerts import message

    tz = ZoneInfo("America/New_York")
    lobby = {"orgs": [{"name": f"Org {i}", "orgId": str(i), "kind": "report"} for i in range(10)],
             "orgCount": 13, "kinds": ["report"], "source": "lda", "sourceLabel": "LDA.gov",
             "url": "https://lda.gov/filings/public/filing/x/print/"}  # fmt: skip
    text = message.describe(_line("lobbying.reported", lobby), "us", tz)
    assert text.startswith("New lobbying report (LDA.gov): Org 0, Org 1") and text.endswith(
        "Org 9 and 3 more"
    )
    meta = message.source_meta(_line("lobbying.reported", lobby), tz)
    assert meta[0] == "filing https://lda.gov/filings/public/filing/x/print/"
    assert meta[-1] == message.LDA_DISCLAIMER  # decision 0324's citation
    signins = {"orgs": [{"name": "Sierra Club", "orgId": "1", "kind": "signin",
                         "position": "pro", "people": 1}], "orgCount": 1,
               "committee": "Natural Resources", "individuals": {"pro": 12, "con": 3}}  # fmt: skip
    assert message.describe(_line("testimony.added", signins), "tx", tz) == (
        "Committee sign-ins, Natural Resources: Sierra Club (support); individuals 12 for,"
        " 3 against"
    )


@pytest.mark.skipif(
    not (
        Path(__file__).resolve().parents[3] / "services/ingest/src/kestrel_ingest/alerts"
    ).exists(),
    reason="open-core mode: requires alerts module",
)
def test_no_message_dates_a_lobbying_event_as_an_action() -> None:
    """The event has no occurred_on, so email and Slack say when it was detected, never "acted"."""
    from kestrel_ingest.alerts import message, slack_send

    lobby = {"orgs": [{"name": "Org 1", "orgId": "1", "kind": "report"}], "orgCount": 1,
             "kinds": ["report"], "source": "pdc", "sourceLabel": "PDC",
             "url": "https://www.pdc.wa.gov/x"}  # fmt: skip
    common: dict[str, Any] = {
        "identifier": "HB 1217", "title": "Housing", "legislature": "Washington", "abbr": "wa",
        "timezone": "America/Los_Angeles", "events": [_line("lobbying.reported", lobby)],
        "positions": [], "workspace_name": "Acme", "bill_url": "https://k/w/acme/bills/b1",
    }  # fmt: skip
    email = message.build(**common, unsubscribe_url="https://k/u")
    slack = json.dumps(slack_send.build_payload(**common))
    for said in (email.text, email.html, slack):
        assert "detected" in said.lower() and "acted " not in said.lower()


@pytest.mark.skipif(
    not (
        Path(__file__).resolve().parents[3] / "services/ingest/src/kestrel_ingest/alerts"
    ).exists(),
    reason="open-core mode: requires alerts module",
)
def test_a_lobbying_or_sign_in_link_opens_its_section() -> None:
    from kestrel_ingest.alerts.send import bill_url_with_event

    url = bill_url_with_event("https://k", "acme", "b1", [_line("lobbying.reported", {})])
    assert url == "https://k/w/acme/bills/b1?event=7#lobbying"
    url = bill_url_with_event("https://k", "acme", "b1", [_line("testimony.added", {})])
    assert url.endswith("?event=7#who-signed-in")
    assert bill_url_with_event("https://k", "a", "b", [_line("vote.recorded", {})]).endswith(
        "?event=7"
    )
